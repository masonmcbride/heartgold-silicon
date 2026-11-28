// Guest32 sequential-RAM IR compiler. SPDX-License-Identifier: MIT
// Input is unoptimized, 32-bit Clang IR. Output uses a private native ABI:
// guest pointers become i32 offsets; the first argument is the host RAM base.
#include "llvm/ADT/MapVector.h"
#include "llvm/ADT/PostOrderIterator.h"
#include "llvm/IR/IRBuilder.h"
#include "llvm/IR/Module.h"
#include "llvm/TargetParser/Triple.h"
#include "llvm/IRReader/IRReader.h"
#include "llvm/IR/Verifier.h"
#include "llvm/Support/SourceMgr.h"
#include "llvm/Support/FileSystem.h"
#include "llvm/Transforms/Utils/PromoteMemToReg.h"
#include "llvm/IR/Dominators.h"
#include "llvm/IR/StructuralHash.h"
#include "llvm/IR/DebugInfo.h"
#include "llvm/Analysis/ValueTracking.h"
#include <map>
#include <functional>
#include <optional>
#include <chrono>
using namespace llvm;

[[noreturn]] static void reject(const Twine &S) {
  errs() << "guest32: unsupported: " << S << '\n'; exit(1);
}
static Type *valueType(Type *T) {
  if (auto *P = dyn_cast<PointerType>(T)) {
    if (P->getAddressSpace()) reject("nondefault address space");
    return Type::getInt32Ty(T->getContext());
  }
  if (T->isIntegerTy() || T->isFloatingPointTy() || T->isVoidTy()) return T;
  if(auto *A=dyn_cast<ArrayType>(T))return ArrayType::get(valueType(A->getElementType()),A->getNumElements());
  if(auto *S=dyn_cast<StructType>(T)){
    SmallVector<Type*> Fields;for(Type *F:S->elements())Fields.push_back(valueType(F));
    return StructType::get(T->getContext(),Fields,S->isPacked());
  }
  reject("aggregate/vector value or call ABI");
}
#include "abi.h"
#include "image.h"
#include "coverage.h"
#include "rules.h"
#include "storage_contract.h"

int semanticSlotsMain(int argc, char **argv);
int objectSymbolsMain(const char *Input,const char *Output);
struct LowerTimes { double parse=0, catalog=0, transform=0, output=0; };
static int lowerOne(int argc, char **argv, LLVMContext *SharedContext=nullptr,
                    std::map<std::string,Image> *Images=nullptr, LowerTimes *Times=nullptr,
                    raw_ostream *JobLog=nullptr, const ABI *PreparedABI=nullptr) {
  raw_ostream &Log=JobLog?*JobLog:outs();
  auto Previous=std::chrono::steady_clock::now();
  auto Mark=[&](double LowerTimes::*Field){
    auto Now=std::chrono::steady_clock::now();
    if(Times)Times->*Field=std::chrono::duration<double>(Now-Previous).count();
    Previous=Now;
  };
  if(argc==4 && StringRef(argv[1])=="--object-symbols")return objectSymbolsMain(argv[2],argv[3]);
  if(argc==3 && StringRef(argv[1])=="--check-image"){LLVMContext C;Image I;I.read(argv[2],C);return 0;}
  if(argc==3 && StringRef(argv[1])=="--check-rules") {
    auto B=MemoryBuffer::getFile(argv[2]);if(!B)reject("cannot read rule catalog");
    Rules Checked((*B)->getBuffer());return 0;
  }
  if(argc==4 && StringRef(argv[1])=="--storage-contract")return storageContract(argv[2],argv[3]);
  if(argc==4 && StringRef(argv[1])=="--storage-contracts")return storageContracts(argv[2],argv[3]);
  if (argc > 1 && StringRef(argv[1]) == "--semantic-slots")
    return semanticSlotsMain(argc - 1, argv + 1);
  if (argc < 3) { errs() << "usage: guest32-lower input.ll output.ll [--asan] [--abi file --native-ir file] [--entry symbol] [--prefix text]\n"; return 2; }
  bool Asan = false, GuestExternals=false, TypedState=false; std::string AbiPath, NativePath, Prefix, Report, ImagePath, SourceDump;
  std::set<std::string> Entries,PrivateInlines;
  for (int I = 3; I < argc; ++I) {
    StringRef Flag(argv[I]);
    if (Flag == "--typed-state") {TypedState=true;continue;}
    if (Flag == "--asan") { Asan = true; continue; }
    if (Flag == "--guest-externals") { GuestExternals=true;continue; }
    if (++I == argc) reject("missing option value");
    if (Flag == "--abi") AbiPath = argv[I];
    else if (Flag == "--native-ir") NativePath = argv[I];
    else if (Flag == "--entry") Entries.insert(argv[I]);
    else if (Flag == "--private-inline") PrivateInlines.insert(argv[I]);
    else if (Flag == "--prefix") Prefix = argv[I];
    else if (Flag == "--diagnose") Report = argv[I];
    else if (Flag == "--image") ImagePath = argv[I];
    else if (Flag == "--source-ir") SourceDump = argv[I];
    else reject("unknown option " + Flag);
  }
  if (AbiPath.empty() != NativePath.empty()) reject("--abi and --native-ir are required together");
  LLVMContext OwnedContext; LLVMContext &C=SharedContext?*SharedContext:OwnedContext;
  SMDiagnostic E;
  auto In = parseIRFile(argv[1], E, C);
  if (!In) { E.print(argv[0], errs()); return 1; }
  if (verifyModule(*In, &errs())) return 1;
  Mark(&LowerTimes::parse);
  if(!SourceDump.empty()){
    std::error_code EC;raw_fd_ostream OS(SourceDump,EC);
    if(EC){errs()<<EC.message()<<'\n';return 1;}
    In->print(OS,nullptr);OS.close();if(OS.has_error())return 1;
  }
  for(const auto &Name:PrivateInlines){
    Function *F=In->getFunction(Name);
    if(!F || !privateInlineEligible(*F))reject("unproved translation-unit inline identity: "+Name);
    F->setLinkage(GlobalValue::InternalLinkage);
    F->setVisibility(GlobalValue::DefaultVisibility);
    F->setMetadata("guest32.private.inline",MDNode::get(C,{}));
  }
  ABI OwnedABI;
  const ABI &Interfaces=PreparedABI?*PreparedABI:OwnedABI;
  if (!AbiPath.empty()) {
    auto Native = parseIRFile(NativePath, E, C);
    if (!Native) { E.print(argv[0], errs()); return 1; }
    if (verifyModule(*Native, &errs())) return 1;
    if (Native->getDataLayout().getPointerSizeInBits() != 64) reject("native ABI needs 64-bit pointers");
    if(PreparedABI)Interfaces.validate(*Native);
    else OwnedABI.read(AbiPath, *Native);
    for (const auto &S : Interfaces.calls) if (Function *F = In->getFunction(S.first)) ABI::checkGuest(*F,S.second);
    for (const auto &S : Interfaces.exports) {
      Function *F = In->getFunction(S.first);
      if (!F || F->isDeclaration()) reject("export has no guest definition: " + S.first);
      ABI::checkGuest(*F,S.second);
    }
  }
  Image LocalImage;Image *SelectedImage=&LocalImage;
  if(!ImagePath.empty()){
    if(Images){
      auto Existing=Images->find(ImagePath);
      if(Existing==Images->end()){
        Image Loaded;Loaded.read(ImagePath,C);
        Existing=Images->emplace(ImagePath,std::move(Loaded)).first;
      }
      // Pure guest providers read the validated worker catalog directly. Entry
      // filtering or native boundary annotations require a private module view.
      if(Entries.empty() && Interfaces.calls.empty())SelectedImage=&Existing->second;
      else LocalImage=Existing->second;
    }else LocalImage.read(ImagePath,C);
  }
  Image &Img=*SelectedImage;
  // Entry-filtered fixtures retain their original TU-local dispatchers.
  if(!Entries.empty())Img.dispatcherImage.clear();
  if(!Interfaces.calls.empty())
    for(auto &Pair:Img.codes)Pair.second.nativeBoundary=Interfaces.calls.count(Pair.second.name);
  Mark(&LowerTimes::catalog);
  if (!Report.empty()) {
    for(Function &F:*In)if(!F.isDeclaration()){
      SmallVector<AllocaInst*> A;for(Instruction &I:F.getEntryBlock())if(auto *X=dyn_cast<AllocaInst>(&I))if(isAllocaPromotable(X))A.push_back(X);
      DominatorTree DT(F);PromoteMemToReg(A,DT);
    }
    auto Issues = coverage(*In,Interfaces);
    json::Array Functions,Globals,Calls;
    for(Function &F:*In)if(!F.isIntrinsic()){
      bool AddressTaken=false;
      for(Use &U:F.uses()){auto *Call=dyn_cast<CallBase>(U.getUser());if(!Call || &U!=&Call->getCalledOperandUse())AddressTaken=true;}
      json::Array Args;for(Argument &A:F.args())Args.push_back(describeType(A.getType()));
      json::Array Uses;for(Argument &A:F.args())Uses.push_back(argumentUse(A));
      std::string Origin;unsigned OriginLine=0;
      if(auto *SP=F.getSubprogram()){Origin=(SP->getDirectory()+"/"+SP->getFilename()).str();OriginLine=SP->getLine();}
      Functions.push_back(json::Object{{"name",F.getName()},{"key",symbolKey(F)},{"params",std::move(Args)},
        {"return",describeType(F.getReturnType())},{"varargs",F.isVarArg()},{"local",F.hasLocalLinkage()},
        {"definition",!F.isDeclaration()},{"source",In->getSourceFileName()},{"sign_return",F.hasRetAttribute(Attribute::SExt)},{"address_taken",AddressTaken},{"argument_uses",std::move(Uses)},
        {"origin",Origin},{"origin_line",(int64_t)OriginLine},{"body_hash",F.isDeclaration()?"":formatv("{0:x}",StructuralHash(F,true)).str()}});
      Functions.back().getAsObject()->try_emplace("returns_twice",F.hasFnAttribute(Attribute::ReturnsTwice));
      Functions.back().getAsObject()->try_emplace("noreturn",F.hasFnAttribute(Attribute::NoReturn));
      Functions.back().getAsObject()->try_emplace("referenced",!F.use_empty());
      Functions.back().getAsObject()->try_emplace("private_inline_eligible",privateInlineEligible(F));
      Functions.back().getAsObject()->try_emplace("private_inline",F.getMetadata("guest32.private.inline")!=nullptr);
      Functions.back().getAsObject()->try_emplace("inline_definition",sourceInlineDefinition(F,false));
    }
    for(GlobalVariable &G:In->globals())if(G.getValueType()->isSized())Globals.push_back(json::Object{{"name",G.getName()},{"key",symbolKey(G)},
      {"size",(int64_t)In->getDataLayout().getTypeAllocSize(G.getValueType()).getFixedValue()},
      {"alignment",(int64_t)G.getAlign().valueOrOne().value()},{"definition",!G.isDeclaration()},{"local",G.hasLocalLinkage()}});
    for(Function &F:*In)if(!F.isDeclaration())for(BasicBlock &BB:F)for(Instruction &I:BB)if(auto *Call=dyn_cast<CallInst>(&I)){
      Function *Target=directCallee(*Call);if(Target && Target->isIntrinsic())continue;
      json::Array Args;for(Value *A:Call->args())Args.push_back(describeType(A->getType()));
      std::string Text;raw_string_ostream OS(Text);I.print(OS);
      json::Object O{{"function",F.getName()},{"target",Target?symbolKey(*Target):""},{"args",std::move(Args)},
        {"return",describeType(Call->getType())},{"result_used",!Call->use_empty()},{"llvm",Text},{"source",In->getSourceFileName()},{"line",0},{"column",0}};
      if(I.getDebugLoc()){O["line"]=(int64_t)I.getDebugLoc().getLine();O["column"]=(int64_t)I.getDebugLoc().getCol();}
      Calls.push_back(std::move(O));
    }
    json::Object O{{"source",In->getSourceFileName()},{"issues",std::move(Issues)},{"functions",std::move(Functions)},{"globals",std::move(Globals)},{"calls",std::move(Calls)}};
    std::error_code EC;raw_fd_ostream OS(Report,EC);if(EC)reject("coverage output");
    OS << formatv("{0:2}",json::Value(std::move(O))) << '\n';return 0;
  }
  std::set<Function *> Selected;
  std::function<void(Function *)> Select = [&](Function *F) {
    if (!Selected.insert(F).second) return;
    for (BasicBlock &BB : *F) for (Instruction &I : BB) if (auto *Call = dyn_cast<CallInst>(&I)) {
      Function *Callee = directCallee(*Call);
      if (Callee && !Callee->isDeclaration() && !Interfaces.calls.count(Callee->getName().str())) Select(Callee);
    }
  };
  if (Entries.empty()) { for (Function &F : *In) if (!F.isDeclaration()) Select(&F); }
  else for (const auto &Name : Entries) {
    Function *F = In->getFunction(Name); if (!F || F->isDeclaration()) reject("missing entry definition: " + Name);
    Select(F);
  }
  for (const auto &S : Interfaces.exports) Select(In->getFunction(S.first));
  std::set<GlobalVariable *> Globals;
  std::function<void(Value *)> Reference = [&](Value *V) {
    if (auto *G = dyn_cast<GlobalVariable>(V)) Globals.insert(G);
    else if (auto *K = dyn_cast<ConstantExpr>(V)) for (Value *A : K->operands()) Reference(A);
  };
  for (Function *F : Selected) for (BasicBlock &BB : *F) for (Instruction &I : BB)
    for (Value *A : I.operands()) Reference(A);
  if(GuestExternals)for(GlobalVariable &G:In->globals())if(G.hasInitializer()){
    Globals.insert(&G);
    std::function<void(Constant*)> Visit=[&](Constant *K){
      if(auto *G=dyn_cast<GlobalVariable>(K)){Globals.insert(G);return;}
      if(isa<Function>(K))return;
      for(Value *V:K->operands())if(auto *A=dyn_cast<Constant>(V))Visit(A);
    };Visit(G.getInitializer());
  }
  const DataLayout DL = In->getDataLayout();
  if (DL.getPointerSizeInBits() != 32 || DL.isBigEndian())
    reject("requires little-endian 32-bit source layout");
  std::map<const AllocaInst*,unsigned> ArgumentHomes;
  // Debug argument declarations identify source formal storage, rather than a
  // local copy that happens to be initialized from a formal argument.
  for(Function *F:Selected)if(hasArgumentHomes(F->getFunctionType())){
    SmallVector<unsigned> Offsets;unsigned Offset=0;
    for(Argument &A:F->args()){
      Offsets.push_back(Offset);Offset+=alignTo(DL.getTypeAllocSize(A.getType()).getFixedValue(),4);
    }
    for(Instruction &I:F->getEntryBlock())if(auto *AI=dyn_cast<AllocaInst>(&I))
      for(auto *D:findDVRDeclares(AI))if(unsigned Arg=D->getVariable()->getArg()){
        if(Arg>Offsets.size())reject("variadic debug argument index");
        ArgumentHomes[AI]=Offsets[Arg-1];
      }
  }
  // Only promotion, never guest optimization, precedes address elaboration.
  for (Function &F : *In) if (Selected.count(&F)) {
    SmallVector<AllocaInst *> A;
    for (Instruction &I : F.getEntryBlock()) if (auto *AI = dyn_cast<AllocaInst>(&I)) {
      if (!isAllocaPromotable(AI)) {
        if (AbiPath.empty()) reject("addressable guest stack frame in " + F.getName());
      } else if(!ArgumentHomes.count(AI))A.push_back(AI);
    }
    DominatorTree DT(F); PromoteMemToReg(A, DT);
    if(F.isVarArg() && GuestExternals && !hasArgumentHomes(F.getFunctionType()))
      reject("variadic definition without named argument homes in "+F.getName());
  }
  Module Out("guest32", C);
  Out.setTargetTriple(Triple("arm64-apple-macosx14.0.0"));
  Out.setDataLayout("e-m:o-i64:64-i128:128-n32:64-S128");
  Rules Contracts(Guest32Rules);
  std::set<std::string> RepresentationFacts;
  Contracts.layout(DL,Out,RepresentationFacts);
  if(!ImagePath.empty())RepresentationFacts.insert("image-catalog");
  std::map<const Value *, Value *> V;
  std::map<const Function *, Function *> Functions;
  std::map<FunctionType*,Function*> Dispatchers;
  std::map<const GlobalVariable*,GlobalVariable*> ExternalAddresses;
  uint64_t Next = 4096;
  // Explicit placements may intentionally overlap (interior labels). Automatic
  // definitions must never accidentally alias any explicitly placed image byte.
  for (const auto &G : Interfaces.globals)
    Next = std::max(Next,(uint64_t)G.second.offset + G.second.size);
  for (GlobalVariable &G : In->globals()) {
    if (!Globals.count(&G)) continue;
    auto Absolute = Interfaces.absoluteSymbols.find(G.getName().str());
    if (Absolute != Interfaces.absoluteSymbols.end()) {
      if (!G.isDeclaration() || G.isThreadLocal() || G.getAddressSpace())
        reject("absolute symbol must be an ordinary external declaration: " + G.getName());
      for (User *U : G.users()) {
        auto *Expression = dyn_cast<ConstantExpr>(U);
        if (!Expression || Expression->getOpcode() != Instruction::PtrToInt ||
            !Expression->getType()->isIntegerTy(32))
          reject("absolute symbol requires a 32-bit address value, not storage: " + G.getName());
      }
      V[&G] = ConstantInt::get(Type::getInt32Ty(C), Absolute->second);
      continue;
    }
    auto Placement = Interfaces.globals.find(G.getName().str());
    if (G.getAddressSpace()) reject("nondefault global address space");
    if (G.isThreadLocal()) reject("TLS global requires guest thread ownership");
    if (G.isDeclaration() && Placement == Interfaces.globals.end()) {
      if(!GuestExternals)reject("external global image placement: " + G.getName());
      ExternalAddresses[&G]=new GlobalVariable(Out,Type::getInt32Ty(C),true,GlobalValue::ExternalLinkage,nullptr,Prefix+"address_"+G.getName());
      continue;
    }
    if (!G.getValueType()->isSized()) {
      // Taking the address of an incomplete external type requires no guessed
      // layout or allocation. Only its owning image's verified coordinate is
      // consumed; typed dereferences still require a concrete LLVM type.
      if(!GuestExternals || !G.isDeclaration() || Placement==Interfaces.globals.end())
        reject("unproved unsized global definition");
      V[&G]=ConstantInt::get(Type::getInt32Ty(C),Placement->second.offset);
      continue;
    }
    if (G.hasInitializer() && !G.getInitializer()->isNullValue() && !GuestExternals)
      reject("nonzero static initializer/relocation");
    Next = alignTo(Next, DL.getABITypeAlign(G.getValueType()));
    auto Size = DL.getTypeAllocSize(G.getValueType()).getFixedValue();
    if (Placement != Interfaces.globals.end()) {
      if (Size > Placement->second.size) reject("global declaration exceeds placement: " + G.getName());
      V[&G] = ConstantInt::get(Type::getInt32Ty(C), Placement->second.offset);
      if(GuestExternals && G.hasInitializer() && !G.hasLocalLinkage())
        new GlobalVariable(Out,Type::getInt32Ty(C),true,GlobalValue::ExternalLinkage,
          ConstantInt::get(Type::getInt32Ty(C),Placement->second.offset),Prefix+"address_"+G.getName());
      Log << G.getName() << " " << Placement->second.offset << " " << Placement->second.size << '\n';
      Next = std::max(Next,(uint64_t)Placement->second.offset + Placement->second.size);
      continue;
    }
    if (!Size) reject("zero-sized global");
    if (Next + Size > UINT32_MAX) reject("global address overflow");
    V[&G] = ConstantInt::get(Type::getInt32Ty(C), Next);
    Log << G.getName() << " " << Next << " " << Size << '\n';
    Next += Size;
  }
  for (Function &F : *In) {
    auto Absolute = Interfaces.absoluteSymbols.find(F.getName().str());
    if (Absolute != Interfaces.absoluteSymbols.end()) {
      if (!F.isDeclaration() || F.isIntrinsic() || F.hasLocalLinkage())
        reject("absolute function symbol must be an external declaration: " + F.getName());
      if (Img.codes.count(symbolKey(F)))
        reject("absolute function symbol also has code identity: " + F.getName());
      for (User *U : F.users()) {
        auto *Expression = dyn_cast<ConstantExpr>(U);
        if (!Expression || Expression->getOpcode() != Instruction::PtrToInt ||
            !Expression->getType()->isIntegerTy(32))
          reject("absolute function symbol requires a 32-bit address value, not a call: " + F.getName());
      }
      V[&F] = ConstantInt::get(Type::getInt32Ty(C), Absolute->second);
      continue;
    }
    if (!Selected.count(&F) && !(GuestExternals && F.isDeclaration() && !F.isIntrinsic())) continue;
    if (F.isVarArg() && !GuestExternals) reject("varargs");
    // Flattening omits zero-length array elements; validate their types too.
    for (Argument &A : F.args()) valueType(A.getType());
    FunctionType *NativeType=guestSignature(F.getFunctionType(),C);
    auto Canonical=Img.codes.find(symbolKey(F));
    if(GuestExternals && Canonical!=Img.codes.end() && Canonical->second.definition)NativeType=guestSignature(Canonical->second.type,C);
    std::string Name=(Prefix+F.getName()).str();
    if(GuestExternals && Canonical!=Img.codes.end())Name=Canonical->second.native;
    auto *NF = Function::Create(NativeType,
                               F.hasLocalLinkage() && !GuestExternals?GlobalValue::InternalLinkage:GlobalValue::ExternalLinkage, Name, Out);
    if(F.hasLocalLinkage() && GuestExternals &&
       (Canonical==Img.codes.end() || !Canonical->second.addressTaken))
      NF->setVisibility(GlobalValue::HiddenVisibility);
    if(GuestExternals && !F.isDeclaration() && Canonical!=Img.codes.end() && Canonical->second.coalesce)NF->setLinkage(GlobalValue::WeakODRLinkage);
    if (Asan) NF->addFnAttr(Attribute::SanitizeAddress);
    if(F.hasFnAttribute(Attribute::ReturnsTwice) || (Canonical!=Img.codes.end() && Canonical->second.returnsTwice))NF->addFnAttr(Attribute::ReturnsTwice);
    if(F.hasFnAttribute(Attribute::NoReturn) || (Canonical!=Img.codes.end() && Canonical->second.noReturn))NF->addFnAttr(Attribute::NoReturn);
    Functions[&F] = NF;
    if(GuestExternals && !F.isDeclaration() && !F.hasLocalLinkage() && Canonical!=Img.codes.end()){
      auto Linkage=Canonical->second.coalesce?GlobalValue::WeakODRLinkage:GlobalValue::ExternalLinkage;
      new GlobalVariable(Out,Type::getInt32Ty(C),true,Linkage,
        ConstantInt::get(Type::getInt32Ty(C),Canonical->second.address),"guest32_code_address_"+F.getName());
    }
  }
  for (Function &F : *In) if (Selected.count(&F)) {
    Function *NF = Functions.at(&F);
    auto Arg = NF->arg_begin(); Value *Base = &*Arg++; Base->setName("ram");
    std::map<const BasicBlock *, BasicBlock *> Blocks;
    for (BasicBlock &BB : F) Blocks[&BB] = BasicBlock::Create(C, BB.getName(), NF);
    IRBuilder<> Arguments(Blocks.at(&F.getEntryBlock()));
    for(Argument &A:F.args())V[&A]=rebuildArgument(Arguments,A.getType(),Arg);
    auto Owner=Img.codes.find(symbolKey(F));
    if(GuestExternals && Owner!=Img.codes.end() && Owner->second.overlayOwner>=0){
      if(!Owner->second.address)reject("overlay entry requires stable code identity");
      runtime(Arguments,Out,"g32_check_code_image",Arguments.getVoidTy(),
        {Base,Arguments.getInt32(Owner->second.address),Arguments.getInt32(Owner->second.overlayOwner),NF});
    }
    Value *Homes=hasArgumentHomes(F.getFunctionType())?&*Arg:nullptr;
    Value *ImplicitR0=!Homes && Arg!=NF->arg_end()?&*Arg:nullptr;
    bool HasFrame=false;
    for(BasicBlock &BB:F)for(Instruction &I:BB)if(isa<AllocaInst>(I))HasFrame=true;
    for(Argument &A:F.args())HasFrame|=A.hasByValAttr();
    for(const auto &E:Img.registerEdges)if(E.mode=="indirect-result" && E.source==In->getSourceFileName() && E.function==F.getName())HasFrame=true;
    Value *Frame=nullptr;
    if(HasFrame){IRBuilder<> B(Blocks.at(&F.getEntryBlock()));Frame=runtime(B,Out,"g32_frame_enter",B.getPtrTy(),{Base});}
    // One original result home per static call, allocated once per invocation.
    // Repeated calls in loops reuse this home instead of growing guest RAM.
    std::map<const Instruction*,Value*> ResultHomes;
    for(BasicBlock &BB:F)for(Instruction &I:BB)if(auto *Call=dyn_cast<CallInst>(&I)){
      auto *Callee=directCallee(*Call);if(!Callee || !I.getDebugLoc())continue;
      for(const auto &E:Img.registerEdges)if(E.mode=="indirect-result" && E.source==In->getSourceFileName() && E.function==F.getName() && E.target==Callee->getName() && E.line==I.getDebugLoc().getLine()){
        if(ResultHomes.count(&I) || E.resultBytes!=4 || !Call->getType()->isIntegerTy(32))reject("indirect result home shape");
        IRBuilder<> B(Blocks.at(&F.getEntryBlock()));
        ResultHomes[&I]=runtime(B,Out,"g32_stack_alloc",B.getInt32Ty(),{Base,Frame,B.getInt64(E.resultBytes),B.getInt32(4)});
      }
    }
    for(Argument &A:F.args())if(A.hasByValAttr()){
      IRBuilder<> B(Blocks.at(&F.getEntryBlock()));Type *T=A.getParamByValType();
      uint64_t Size=DL.getTypeAllocSize(T).getFixedValue();
      Value *Copy=runtime(B,Out,"g32_stack_alloc",B.getInt32Ty(),{Base,Frame,B.getInt64(Size),B.getInt32(DL.getABITypeAlign(T).value())});
      Value *Dest=runtime(B,Out,"g32_resolve",B.getPtrTy(),{Base,Copy,B.getInt32(Size),B.getInt32(0)});
      Value *Source=runtime(B,Out,"g32_resolve",B.getPtrTy(),{Base,V.at(&A),B.getInt32(Size),B.getInt32(0)});
      B.CreateMemCpy(Dest,Align(1),Source,Align(1),Size);V[&A]=Copy;
    }
    IRBuilder<> *Current=nullptr;
    auto Get = [&](Value *X) -> Value * {return constantValue(X,*Current,DL,V,Img,ExternalAddresses);};
    // Create all PHIs before translating edges, including loop backedges.
    for (BasicBlock &BB : F) for (PHINode &P : BB.phis())
      V[&P] = PHINode::Create(valueType(P.getType()), P.getNumIncomingValues(), "", Blocks.at(&BB));
    // LLVM block layout is not dominance order. Lower reachable definitions
    // before their non-PHI uses; PHIs/backedges remain resolved in the final
    // edge pass. Keep original unreachable blocks as well, without inventing
    // reachability or changing the original CFG.
    SmallVector<BasicBlock *> Order;
    std::set<BasicBlock *> Visited;
    for(BasicBlock *BB:ReversePostOrderTraversal<Function *>(&F)){
      Order.push_back(BB);Visited.insert(BB);
    }
    for(BasicBlock &BB:F)if(!Visited.count(&BB))Order.push_back(&BB);
    for (BasicBlock *Original : Order) {
      BasicBlock &BB=*Original;
      IRBuilder<> B(Blocks.at(&BB));
      Current=&B;
      Value *PreviousResult=nullptr;std::string PreviousTarget;
      bool PreviousSign=false,PreviousZero=false;
      std::function<Value*(Type*,Value*,bool)> LoadGuest;
      std::function<void(Type*,Value*,Value*,bool)> StoreGuest;
      auto Span=[&](Value *Offset,Type *T){
        if(!AbiPath.empty())return runtime(B,Out,"g32_resolve",B.getPtrTy(),{Base,Offset,B.getInt32(DL.getTypeStoreSize(T).getFixedValue()),B.getInt32(0)});
        return B.CreateGEP(B.getInt8Ty(),Base,B.CreateZExt(Offset,B.getInt64Ty()));
      };
      LoadGuest=[&](Type *T,Value *Offset,bool Volatile)->Value*{
        if(T->isAggregateType()){
          Value *Result=PoisonValue::get(valueType(T));
          unsigned Count=isa<StructType>(T)?cast<StructType>(T)->getNumElements():cast<ArrayType>(T)->getNumElements();
          for(unsigned J=0;J<Count;++J){
            Type *E=isa<StructType>(T)?cast<StructType>(T)->getElementType(J):cast<ArrayType>(T)->getElementType();
            uint64_t N=isa<StructType>(T)?DL.getStructLayout(cast<StructType>(T))->getElementOffset(J):J*DL.getTypeAllocSize(E).getFixedValue();
            Result=B.CreateInsertValue(Result,LoadGuest(E,B.CreateAdd(Offset,B.getInt32(N)),Volatile),{J});
          }return Result;
        }
        if(TypedState && DL.getTypeStoreSize(T).getFixedValue()<=8){
          Value *Bits=runtime(B,Out,"g32_read_bits",B.getInt64Ty(),{Base,Offset,B.getInt32(DL.getTypeStoreSize(T).getFixedValue()),B.getInt32(Volatile)});
          Type *VT=valueType(T);if(VT->isIntegerTy())return B.CreateZExtOrTrunc(Bits,VT);
          return B.CreateBitCast(B.CreateTrunc(Bits,IntegerType::get(C,VT->getPrimitiveSizeInBits().getFixedValue())),VT);
        }
        auto *L=B.CreateAlignedLoad(valueType(T),Span(Offset,T),Align(1));L->setVolatile(Volatile);return L;
      };
      StoreGuest=[&](Type *T,Value *Offset,Value *Value,bool Volatile){
        if(T->isAggregateType()){
          unsigned Count=isa<StructType>(T)?cast<StructType>(T)->getNumElements():cast<ArrayType>(T)->getNumElements();
          for(unsigned J=0;J<Count;++J){
            Type *E=isa<StructType>(T)?cast<StructType>(T)->getElementType(J):cast<ArrayType>(T)->getElementType();
            uint64_t N=isa<StructType>(T)?DL.getStructLayout(cast<StructType>(T))->getElementOffset(J):J*DL.getTypeAllocSize(E).getFixedValue();
            StoreGuest(E,B.CreateAdd(Offset,B.getInt32(N)),B.CreateExtractValue(Value,{J}),Volatile);
          }return;
        }
        if(TypedState && DL.getTypeStoreSize(T).getFixedValue()<=8){
          llvm::Value *Bits=Value;
          if(!Bits->getType()->isIntegerTy())Bits=B.CreateBitCast(Bits,IntegerType::get(C,Bits->getType()->getPrimitiveSizeInBits().getFixedValue()));
          Bits=B.CreateZExtOrTrunc(Bits,B.getInt64Ty());
          runtime(B,Out,"g32_write_bits",B.getVoidTy(),{Base,Offset,B.getInt32(DL.getTypeStoreSize(T).getFixedValue()),Bits,B.getInt32(Volatile)});return;
        }
        auto *S=B.CreateAlignedStore(Value,Span(Offset,T),Align(1));S->setVolatile(Volatile);
      };
      for (Instruction &I : BB) {
        if (isa<PHINode>(I)) continue;
        Contracts.instruction(I,Out,RepresentationFacts);
        Value *R = nullptr;
        if (auto *A = dyn_cast<AllocaInst>(&I)) {
          if(ArgumentHomes.count(A)){
            if(!Homes)reject("missing variadic formal home");
            V[&I]=B.CreateAdd(Homes,B.getInt32(ArgumentHomes.at(A)));continue;
          }
          Value *Bytes=B.CreateMul(B.CreateZExtOrTrunc(Get(A->getArraySize()),B.getInt64Ty()),B.getInt64(DL.getTypeAllocSize(A->getAllocatedType()).getFixedValue()));
          R=runtime(B,Out,"g32_stack_alloc",B.getInt32Ty(),{Base,Frame,Bytes,B.getInt32(A->getAlign().value())});
        } else if (auto *G = dyn_cast<GetElementPtrInst>(&I)) {
          SmallMapVector<Value *, APInt, 4> Vars; APInt Const(32, 0);
          if (!G->collectOffset(DL, 32, Vars, Const)) reject("nonlinear GEP");
          R = B.CreateAdd(Get(G->getPointerOperand()), B.getInt32(Const.getZExtValue()));
          for (auto &Term : Vars) {
            Value *Index = B.CreateSExtOrTrunc(Get(Term.first), B.getInt32Ty());
            R = B.CreateAdd(R, B.CreateMul(Index, B.getInt32(Term.second.getZExtValue())));
          }
        } else if (auto *L = dyn_cast<LoadInst>(&I)) {
          if (L->isAtomic() || (L->isVolatile() && !GuestExternals)) reject("atomic/volatile effect");
          R = LoadGuest(L->getType(),Get(L->getPointerOperand()),L->isVolatile());
        } else if (auto *S = dyn_cast<StoreInst>(&I)) {
          if (S->isAtomic() || (S->isVolatile() && !GuestExternals)) reject("atomic/volatile effect");
          StoreGuest(S->getValueOperand()->getType(),Get(S->getPointerOperand()),Get(S->getValueOperand()),S->isVolatile());R=nullptr;
        } else if(auto *X=dyn_cast<ExtractValueInst>(&I)){
          R=B.CreateExtractValue(Get(X->getAggregateOperand()),X->getIndices());
        } else if(auto *X=dyn_cast<InsertValueInst>(&I)){
          R=B.CreateInsertValue(Get(X->getAggregateOperand()),Get(X->getInsertedValueOperand()),X->getIndices());
        } else if(I.getOpcode()==Instruction::FNeg){
          R=B.CreateFNeg(Get(I.getOperand(0)));
        } else if (auto *X = dyn_cast<BinaryOperator>(&I)) {
          R = B.CreateBinOp(X->getOpcode(), Get(X->getOperand(0)), Get(X->getOperand(1)));
        } else if (auto *X = dyn_cast<ICmpInst>(&I)) {
          R = B.CreateICmp(X->getPredicate(), Get(X->getOperand(0)), Get(X->getOperand(1)));
        } else if (auto *X = dyn_cast<FCmpInst>(&I)) {
          R=B.CreateFCmp(X->getPredicate(),Get(X->getOperand(0)),Get(X->getOperand(1)));
        } else if (auto *X = dyn_cast<CastInst>(&I)) {
          Value *A = Get(X->getOperand(0)); Type *T = valueType(X->getType());
          if (X->getOpcode() == Instruction::PtrToInt || X->getOpcode() == Instruction::IntToPtr)
            R = B.CreateZExtOrTrunc(A, T);
          else if (A->getType() == T) R = A;
          else R = B.CreateCast(X->getOpcode(), A, T);
        } else if (auto *X = dyn_cast<SelectInst>(&I)) {
          R = B.CreateSelect(Get(X->getCondition()), Get(X->getTrueValue()), Get(X->getFalseValue()));
        } else if (auto *X = dyn_cast<CondBrInst>(&I)) {
          R = B.CreateCondBr(Get(X->getCondition()), Blocks.at(X->getSuccessor(0)), Blocks.at(X->getSuccessor(1)));
        } else if (auto *X = dyn_cast<UncondBrInst>(&I)) {
          R = B.CreateBr(Blocks.at(X->getSuccessor(0)));
        } else if (auto *X = dyn_cast<SwitchInst>(&I)) {
          auto *S=B.CreateSwitch(Get(X->getCondition()),Blocks.at(X->getDefaultDest()),X->getNumCases());
          for(auto Case:X->cases())S->addCase(Case.getCaseValue(),Blocks.at(Case.getCaseSuccessor()));R=S;
        } else if (auto *X = dyn_cast<ReturnInst>(&I)) {
          auto Contract=Img.codes.find(symbolKey(F));
          if(Contract!=Img.codes.end() && !Contract->second.returnHook.empty()){
            SmallVector<Value*> Args{Base};
            for(unsigned Index:Contract->second.returnArguments)Args.push_back(V.at(F.getArg(Index)));
            runtime(B,Out,Contract->second.returnHook,B.getVoidTy(),Args);
          }
          if(Frame){
            if(X->getReturnValue() && X->getReturnValue()->getType()->isPointerTy())
              runtime(B,Out,"g32_check_return",B.getVoidTy(),{Base,Frame,Get(X->getReturnValue())});
            runtime(B,Out,"g32_frame_leave",B.getVoidTy(),{Base,Frame});
          }
          R = X->getReturnValue() ? B.CreateRet(Get(X->getReturnValue())) : B.CreateRetVoid();
        } else if(isa<UnreachableInst>(I)){
          R=B.CreateUnreachable();
        } else if (auto *X = dyn_cast<CallInst>(&I)) {
          Function *Callee = directCallee(*X);
          if(!Callee && GuestExternals){
            SmallVector<Value*> Args{Base};SmallVector<Type*> Types;
            for(Value *A:X->args())flattenValue(B,Get(A),Args);
            for(Value *A:Args)Types.push_back(A->getType());
            FunctionType *Site=FunctionType::get(valueType(X->getType()),Types,false);
            auto *Dispatcher=indirectDispatcher(Out,Img,Interfaces,*In,Prefix,Site,Dispatchers);
            Args.insert(Args.begin()+1,Get(X->getCalledOperand()));
            R=B.CreateCall(Dispatcher,Args);V[&I]=R;continue;
          }
          if(Callee && Callee->isIntrinsic()){
            if(auto *M=dyn_cast<MemIntrinsic>(X)){
              Value *N=Get(M->getLength());
              auto Resolve=[&](Value *P){return runtime(B,Out,"g32_memory_span",B.getPtrTy(),{Base,Get(P),N});};
              Value *Dest=Resolve(M->getRawDest());
              if(auto *T=dyn_cast<MemTransferInst>(M)){
                if(isa<MemMoveInst>(M))R=B.CreateMemMove(Dest,Align(1),Resolve(T->getRawSource()),Align(1),N,M->isVolatile());
                else R=B.CreateMemCpy(Dest,Align(1),Resolve(T->getRawSource()),Align(1),N,M->isVolatile());
              }
              else R=B.CreateMemSet(Dest,Get(cast<MemSetInst>(M)->getValue()),N,Align(1),M->isVolatile());
            } else if(Callee->getIntrinsicID()==Intrinsic::fmuladd){
              SmallVector<Value*> Args;for(Value *A:X->args())Args.push_back(Get(A));
              R=B.CreateCall(Intrinsic::getOrInsertDeclaration(&Out,Intrinsic::fmuladd,{X->getType()}),Args);
            } else {
              switch(Callee->getIntrinsicID()){
              case Intrinsic::ctlz:case Intrinsic::cttz:case Intrinsic::ctpop:case Intrinsic::bswap:
              case Intrinsic::bitreverse:case Intrinsic::fshl:case Intrinsic::fshr:case Intrinsic::fabs:
              case Intrinsic::abs:case Intrinsic::smax:case Intrinsic::smin:case Intrinsic::umax:case Intrinsic::umin:
              case Intrinsic::sqrt:case Intrinsic::floor:case Intrinsic::ceil:case Intrinsic::trunc:
              case Intrinsic::round:case Intrinsic::roundeven:{
                SmallVector<Value*> Args;for(Value *A:X->args())Args.push_back(Get(A));
                R=B.CreateCall(Out.getOrInsertFunction(Callee->getName(),Callee->getFunctionType()),Args);break;
              }
              default:reject("intrinsic "+Callee->getName());
              }
            }
            V[&I]=R;continue;
          }
          auto Boundary = Interfaces.calls.find(Callee ? Callee->getName().str() : "");
          if (Boundary != Interfaces.calls.end()) {
            const auto &S = Boundary->second; SmallVector<Value *> GuestArgs;
            if(X->arg_size()!=S.args.size() || X->getType()!=ABI::nativeType(C,S.result))reject("callsite ABI signature: "+Callee->getName());
            auto BoundaryFacts=RepresentationFacts;BoundaryFacts.insert("typed-boundary");
            Contracts.apply("boundary",Out,BoundaryFacts);
            for (Value *A : X->args()) GuestArgs.push_back(Get(A));
            R = bridgeCall(B,Out,Base,S,GuestArgs);
            V[&I] = R; continue;
          }
          if (!Callee || !Functions.count(Callee))
            reject("external/indirect call boundary: " + I.getFunction()->getName() +
                   " -> " + (Callee ? Callee->getName() : StringRef("<indirect>")));
          SmallVector<Value *> Args{Base}; for (Value *A : X->args()) Args.push_back(Get(A));
          auto K=Img.codes.find(symbolKey(*Callee));
          bool Known=K!=Img.codes.end() && K->second.definition;
          const RegisterEdge *Edge=nullptr;
          for(const auto &E:Img.registerEdges)if(E.source==In->getSourceFileName() && E.function==F.getName() && E.target==Callee->getName() && I.getDebugLoc() && E.line==I.getDebugLoc().getLine()){
            if(Edge)reject("duplicate register edge");Edge=&E;
          }
          if(Edge && Edge->mode=="previous-result"){
            if(X->arg_size()!=0 || Edge->argument!=0)reject("register result edge argument shape");
            if(PreviousTarget!=Edge->previous || !PreviousResult || !PreviousResult->getType()->isIntegerTy())reject("register edge producer mismatch in "+F.getName());
            if(PreviousResult->getType()->getIntegerBitWidth()>32)reject("register result exceeds one ARM register");
            Value *Word=PreviousResult;
            if(Word->getType()->getIntegerBitWidth()<32){
              if(PreviousSign==PreviousZero)reject("unproved upper ARM result bits");
              Word=PreviousSign?B.CreateSExt(Word,B.getInt32Ty()):B.CreateZExt(Word,B.getInt32Ty());
            }
            Args.push_back(Word);
          }else if(Edge && Edge->mode=="live-in"){
            if(!ImplicitR0)reject("missing register live-in");Args.push_back(ImplicitR0);
          }else if(Edge && Edge->mode=="dominating-global"){
            if(X->arg_size()!=0 || Edge->global.empty())reject("register global-value call shape");
            // Recover the original tested load through a linear predecessor
            // chain. Never reload mutable storage or guess a register value.
            BasicBlock *Next=&BB;LoadInst *Saved=nullptr;std::set<BasicBlock*> Seen;
            for(Instruction &Before:BB){
              if(&Before==&I)break;
              if(auto *Call=dyn_cast<CallInst>(&Before);Call && (!Call->getCalledFunction() || !Call->getCalledFunction()->isIntrinsic()))
                reject("register global-value has intervening call");
            }
            while(Seen.insert(Next).second){
              BasicBlock *Pred=Next->getSinglePredecessor();if(!Pred)break;
              auto *Branch=dyn_cast<CondBrInst>(Pred->getTerminator());
              auto *Cmp=Branch?dyn_cast<ICmpInst>(Branch->getCondition()):nullptr;
              auto *Zero=Cmp?dyn_cast<Constant>(Cmp->getOperand(1)):nullptr;
              auto *Load=Cmp?dyn_cast<LoadInst>(Cmp->getOperand(0)):nullptr;
              if(Load && (Load->getType()->isIntegerTy(32) || Load->getType()->isPointerTy()) && Zero && Zero->isNullValue() &&
                 Cmp->getPredicate()==ICmpInst::ICMP_NE && Branch->getSuccessor(0)==Next){
                int64_t Offset=0;auto *Global=dyn_cast<GlobalVariable>(GetPointerBaseWithConstantOffset(Load->getPointerOperand(),Offset,DL));
                if(Global && Global->getName()==Edge->global && Offset==Edge->offset){Saved=Load;break;}
              }
              for(Instruction &Before:*Pred)if(auto *Call=dyn_cast<CallInst>(&Before))
                if(!Call->getCalledFunction() || !Call->getCalledFunction()->isIntrinsic())reject("register global-value has intervening call");
              Next=Pred;
            }
            if(!Saved)reject("register global-value producer mismatch");
            Args.push_back(Get(Saved));
          }else if(Edge && Edge->mode=="branch-value"){
            // Original r0 is the saved field tested by the incoming branch.
            // Require that exact SSA load, not a later reload after callbacks.
            BasicBlock *Pred=BB.getSinglePredecessor();
            auto *Branch=Pred?dyn_cast<CondBrInst>(Pred->getTerminator()):nullptr;
            auto *Cmp=Branch?dyn_cast<ICmpInst>(Branch->getCondition()):nullptr;
            auto *Zero=Cmp?dyn_cast<ConstantInt>(Cmp->getOperand(1)):nullptr;
            auto *Load=Cmp?dyn_cast<LoadInst>(Cmp->getOperand(0)):nullptr;
            if(X->arg_size()!=0 || !Branch || Branch->getSuccessor(0)!=&BB || !Cmp ||
               Cmp->getPredicate()!=ICmpInst::ICMP_NE || !Zero || !Zero->isZero() ||
               !Load || !Load->getType()->isIntegerTy(32) || Edge->argument>=F.arg_size())
              reject("register branch-value shape mismatch");
            int64_t Offset=0;
            Value *Origin=GetPointerBaseWithConstantOffset(Load->getPointerOperand(),Offset,DL);
            if(Origin!=F.getArg(Edge->argument) || Offset!=Edge->offset)
              reject("register branch-value field mismatch");
            Args.push_back(Get(Load));
          }
          Type *ResultType=X->use_empty()?B.getVoidTy():valueType(X->getType());
          bool Preserved=Edge && Edge->mode=="preserved-argument";
          bool IndirectResult=Edge && Edge->mode=="indirect-result";
          if(IndirectResult){
            if(!Known || !K->second.type->getReturnType()->isVoidTy() ||
               K->second.type->getNumParams()==0 || !K->second.type->getParamType(0)->isPointerTy() ||
               !ResultHomes.count(&I))reject("indirect result provider shape");
            Args.insert(Args.begin()+1,ResultHomes.at(&I));
          }
          R = guestCall(B,Functions.at(Callee),Args,(Preserved || IndirectResult)?B.getVoidTy():ResultType,K!=Img.codes.end() && K->second.signReturn,
                        X->getFunctionType()->isVarArg() || (GuestExternals && Known),Known?&K->second.used:nullptr,
                        hasArgumentHomes(Known?K->second.type:Callee->getFunctionType()));
          if(IndirectResult){
            Value *Address=runtime(B,Out,"g32_resolve",B.getPtrTy(),{Base,ResultHomes.at(&I),B.getInt32(4),B.getInt32(0)});
            auto *Loaded=B.CreateLoad(B.getInt32Ty(),Address);Loaded->setAlignment(Align(4));R=Loaded;
          }
          if(Preserved){if(Edge->argument+1>=Args.size())reject("register return argument index");R=adaptScalar(B,Args[Edge->argument+1],ResultType);}
          PreviousResult=R;PreviousTarget=Callee->getName().str();
          PreviousSign=X->hasRetAttr(Attribute::SExt) || Callee->hasRetAttribute(Attribute::SExt);
          PreviousZero=X->hasRetAttr(Attribute::ZExt) || Callee->hasRetAttribute(Attribute::ZExt);
        } else reject("instruction " + Twine(I.getOpcodeName()));
        V[&I] = R;
      }
    }
    for (BasicBlock &BB : F) for (PHINode &P : BB.phis()) {
      auto *NP = cast<PHINode>(V.at(&P));
      for (unsigned J = 0; J < P.getNumIncomingValues(); ++J)
        { IRBuilder<> Edge(Blocks.at(P.getIncomingBlock(J))->getTerminator());Current=&Edge;
          NP->addIncoming(Get(P.getIncomingValue(J)), Blocks.at(P.getIncomingBlock(J))); }
    }
  }
  if(GuestExternals){
    // One explicit, caller-invoked initializer per original C member.
    auto *Init=Function::Create(FunctionType::get(Type::getVoidTy(C),{PointerType::getUnqual(C)},false),GlobalValue::ExternalLinkage,
      Prefix+"initialize_"+Twine(hash_value(In->getSourceFileName())).str(),Out);
    IRBuilder<> B(BasicBlock::Create(C,"entry",Init));Value *Base=Init->getArg(0);
    for(GlobalVariable &G:In->globals())if(G.hasInitializer() && V.count(&G)){
      Contracts.apply("static-data",Out,RepresentationFacts);
      uint32_t Offset=(uint32_t)cast<ConstantInt>(V.at(&G))->getZExtValue();
      Value *P=runtime(B,Out,"g32_resolve",B.getPtrTy(),{Base,B.getInt32(Offset),B.getInt32(DL.getTypeAllocSize(G.getValueType()).getFixedValue()),B.getInt32(0)});
      B.CreateMemSet(P,B.getInt8(0),DL.getTypeAllocSize(G.getValueType()).getFixedValue(),Align(1));
      initializeConstant(B,Out,DL,Base,Offset,G.getInitializer(),V,Img,ExternalAddresses);
    }
    B.CreateRetVoid();
  }
  for (const auto &Entry : Interfaces.exports) {
    auto BoundaryFacts=RepresentationFacts;BoundaryFacts.insert("typed-boundary");
    Contracts.apply("boundary",Out,BoundaryFacts);
    const auto &S = Entry.second;
    if(S.entryOwner>=0){
      if(S.result.type=="ptr")reject("owner-bound pointer export requires a verified data lifetime contract");
      auto Code=Img.codes.find(symbolKey(*In->getFunction(Entry.first)));
      if(Code==Img.codes.end() || Code->second.overlayOwner!=S.entryOwner)
        reject("native export lacks matching original image owner: "+Entry.first);
    }
    if (Out.getFunction(S.native)) reject("export symbol collision: " + S.native);
    auto *Wrapper = Function::Create(ABI::nativeSignature(C,S),GlobalValue::ExternalLinkage,S.native,Out);
    if (Asan) Wrapper->addFnAttr(Attribute::SanitizeAddress);
    IRBuilder<> B(BasicBlock::Create(C,"entry",Wrapper));
    auto A = Wrapper->arg_begin(); Value *Base = &*A++;
    Value *Scope=nullptr;
    if(S.entryOwner>=0){
      Scope=runtime(B,Out,"g32_begin_entry_context",B.getPtrTy(),{Base,B.getInt32(S.entryOwner),Wrapper});
      Base=runtime(B,Out,"g32_entry_context_arena",B.getPtrTy(),{Scope});
    }
    SmallVector<Value *> NativeArgs, GuestArgs, CallArgs{Base};
    for (; A != Wrapper->arg_end(); ++A) NativeArgs.push_back(&*A);
    Value *Epoch = S.result.role == "owned" ? runtime(B,Out,"g32_epoch",B.getInt64Ty(),{Base}) : nullptr;
    for (unsigned J = 0; J < S.args.size(); ++J) {
      Value *G = S.args[J].type == "ptr" ? encode(B,Out,Base,NativeArgs[J],S.args[J],NativeArgs) : NativeArgs[J];
      GuestArgs.push_back(G); CallArgs.push_back(G);
    }
    Value *R = B.CreateCall(Functions.at(In->getFunction(Entry.first)),CallArgs);
    postconditions(B,Out,Base,S,GuestArgs,R,Epoch);
    if (S.result.type == "ptr") R = decode(B,Out,Base,R,S.result,GuestArgs);
    if(Scope)runtime(B,Out,"g32_end_entry_context",B.getVoidTy(),{Scope});
    if (S.result.type == "void") B.CreateRetVoid(); else B.CreateRet(R);
  }
  Contracts.evidence(Out);
  if (verifyModule(Out, &errs())) return 1;
  Mark(&LowerTimes::transform);
  std::error_code EC; raw_fd_ostream OS(argv[2], EC);
  if (EC) { errs() << EC.message() << '\n'; return 1; }
  Out.print(OS, nullptr);
  OS.close();if(OS.has_error())return 1;
  Mark(&LowerTimes::output);
  return 0;
}

#include "lower_batch.h"

int main(int argc,char **argv){
  if(argc==4 && StringRef(argv[1])=="--lower-batch")return lowerBatch(argv[2],argv[3]);
  return lowerOne(argc,argv);
}
