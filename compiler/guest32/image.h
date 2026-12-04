// Symbol identity and constants in a relocatable guest image. MIT
#include "llvm/ADT/StringMap.h"
#include <memory>
#include "llvm/IR/Operator.h"
#include "llvm/IR/IntrinsicInst.h"
#include "llvm/IR/Intrinsics.h"
static Function *directCallee(const CallBase &Call){return dyn_cast<Function>(Call.getCalledOperand()->stripPointerCasts());}
static std::string typeText(Type *T){std::string S;raw_string_ostream OS(S);T->print(OS);return S;}
static json::Value describeType(Type *T){
  if(auto *A=dyn_cast<ArrayType>(T))return json::Object{{"array",(int64_t)A->getNumElements()},{"element",describeType(A->getElementType())}};
  if(auto *S=dyn_cast<StructType>(T)){json::Array E;for(Type *T:S->elements())E.push_back(describeType(T));return json::Object{{"struct",std::move(E)}};}
  return typeText(T);
}
// Context-free signature shapes are decoded once with the image snapshot.
// Only LLVM's interned types are materialized in the calling worker's context.
struct ImageType {
  enum Kind { Void, Pointer, Float, Double, Integer, Array, Struct } kind;
  uint64_t extent=0;
  std::vector<ImageType> children;
  static ImageType read(const json::Value &V){
    if(auto S=V.getAsString()){
      if(*S=="void")return {Void};if(*S=="ptr")return {Pointer};
      if(*S=="float")return {Float};if(*S=="double")return {Double};
      unsigned N=0;
      if(S->starts_with("i") && !S->drop_front().getAsInteger(10,N) && N && N<=IntegerType::MAX_INT_BITS)
        return {Integer,N};
    }
    if(auto *O=V.getAsObject()){
      if(auto N=O->getInteger("array")){
        auto *Element=O->get("element");
        if(*N<0 || !Element)reject("image array signature");
        return {Array,(uint64_t)*N,{read(*Element)}};
      }
      if(auto *A=O->getArray("struct")){
        ImageType T{Struct};for(const auto &E:*A)T.children.push_back(read(E));return T;
      }
    }
    reject("unsupported image signature type");
  }
  Type *get(LLVMContext &C) const {
    switch(kind){
      case Void:return Type::getVoidTy(C);
      case Pointer:return PointerType::getUnqual(C);
      case Float:return Type::getFloatTy(C);
      case Double:return Type::getDoubleTy(C);
      case Integer:return IntegerType::get(C,extent);
      case Array:return ArrayType::get(children.front().get(C),extent);
      case Struct:{SmallVector<Type*> Fields;for(const auto &E:children)Fields.push_back(E.get(C));return StructType::get(C,Fields);}
    }
    llvm_unreachable("image signature kind");
  }
};
struct ImageSignature {
  ImageType result;
  std::vector<ImageType> params;
  bool varargs;
  FunctionType *get(LLVMContext &C) const {
    SmallVector<Type*> Args;for(const auto &T:params)Args.push_back(T.get(C));
    return FunctionType::get(result.get(C),Args,varargs);
  }
};
static std::string symbolKey(const GlobalValue &G){
  return G.hasLocalLinkage()?G.getParent()->getSourceFileName()+"|"+G.getName().str():G.getName().str();
}
static bool sourceInlineDefinition(const Function &F,bool Local){
  if(F.isDeclaration() || !F.hasLinkOnceODRLinkage() || F.hasComdat())return false;
  auto *SP=F.getSubprogram();if(!SP || !SP->getLine())return false;
  std::string Origin=(SP->getDirectory()+"/"+SP->getFilename()).str();
  StringRef Source=F.getParent()->getSourceFileName();
  if(Local && (Origin!=Source || !(Source.ends_with(".cpp") || Source.ends_with(".cc") || Source.ends_with(".cxx"))))return false;
  auto File=MemoryBuffer::getFile(Origin);if(!File)return false;
  StringRef Text=(*File)->getBuffer();unsigned Line=1;
  while(Line<SP->getLine() && Text.contains('\n')){Text=Text.split('\n').second;++Line;}
  Text=Text.split('\n').first.ltrim();
  if(Line!=SP->getLine())return false;
  StringRef Explicit=Text;
  bool Inline=Explicit.consume_front("inline") && !Explicit.empty() &&
              (Explicit.front()==' ' || Explicit.front()=='\t');
  // C++ definitions at their in-class declaration are implicitly inline.
  // Out-of-class definitions, headers and qualified same-line definitions
  // are excluded; merely having a class scope is not sufficient evidence.
  auto *Class=dyn_cast<DICompositeType>(SP->getScope());
  auto *Declaration=SP->getDeclaration();
  bool InClass=Class && !Class->isForwardDecl() && Declaration &&
      Declaration->getLine()==SP->getLine() && Declaration->getFile()==SP->getFile() &&
      Declaration->getScope()==SP->getScope() && !Text.split('(').first.contains("::");
  bool Generated=Class && SP->isArtificial() && Declaration &&
      Declaration->getScope()==SP->getScope() && Class->getFile()==SP->getFile();
  StringRef Friend=Text;
  bool FriendDefinition=Friend.consume_front("friend") && !Friend.empty() &&
      (Friend.front()==' ' || Friend.front()=='\t');
  if(!Inline && !InClass && !Generated && !FriendDefinition)return false;
  return true;
}
static bool privateInlineEligible(const Function &F){
  if(!sourceInlineDefinition(F,false))return false;
  StringRef Source=F.getParent()->getSourceFileName();
  if(!(Source.ends_with(".cpp") || Source.ends_with(".cc") || Source.ends_with(".cxx")))return false;
  for(const Use &U:F.uses()){
    auto *Call=dyn_cast<CallBase>(U.getUser());
    if(!Call || &U!=&Call->getCalledOperandUse())return false;
  }
  return true;
}
struct CodeSymbol {
  uint32_t address;
  std::string key,name,source,native;
  std::shared_ptr<const ImageSignature> signature;
  FunctionType *type(LLVMContext &C) const { return signature->get(C); }
  bool local, signReturn, addressTaken, definition,coalesce;
  std::vector<bool> used;
  bool returnsTwice=false,noReturn=false,executable=true,nativeBoundary=false;
  std::string returnHook;
  std::vector<unsigned> returnArguments;
  // Optional original overlay owner; absent for resident/legacy catalogs.
  int64_t overlayOwner=-1;
};
struct RegisterEdge {
  std::string source,function,target,previous,mode; unsigned line,argument,offset,resultBytes;
  std::string global;
};
// A dictionary of field names plus fixed-width rows avoids reparsing identical
// object keys for every code identity. Object catalogs retain their original
// representation; both forms feed the same semantic validation below.
struct CodeRecord {
  const json::Object *object=nullptr;
  const json::Array *row=nullptr;
  const StringMap<unsigned> &fields;
  uint64_t present=0;
  CodeRecord(const json::Value &V,const StringMap<unsigned> &Fields)
      : fields(Fields) {
    if(fields.empty()){
      object=V.getAsObject();if(!object)reject("image code record object");
    }else{
      row=V.getAsArray();
      if(!row || row->size()!=fields.size()+1)reject("image code row width");
      auto Mask=(*row)[0].getAsInteger();
      if(!Mask || *Mask<0 || (uint64_t)*Mask>>fields.size())reject("image code row presence mask");
      present=*Mask;
    }
  }
  const json::Value *get(StringRef Key) const {
    if(object)return object->get(Key);
    auto Field=fields.find(Key);
    if(Field==fields.end() || !(present&(uint64_t(1)<<Field->second)))return nullptr;
    return &(*row)[Field->second+1];
  }
  std::optional<int64_t> getInteger(StringRef K) const {auto *V=get(K);return V?V->getAsInteger():std::nullopt;}
  std::optional<bool> getBoolean(StringRef K) const {auto *V=get(K);return V?V->getAsBoolean():std::nullopt;}
  std::optional<StringRef> getString(StringRef K) const {auto *V=get(K);return V?V->getAsString():std::nullopt;}
  const json::Array *getArray(StringRef K) const {auto *V=get(K);return V?V->getAsArray():nullptr;}
};
struct Image {
  bool directCallsOnly=false;
  std::map<std::string,std::string> dispatchOwners;
  std::string dispatcherImage;
  std::vector<RegisterEdge> registerEdges;
  StringMap<StringMap<std::vector<unsigned>>> registerByFunction;
  std::vector<std::string> callbackKeys;
  ArrayRef<unsigned> edgesFor(StringRef Source,StringRef Function) const {
    auto Unit=registerByFunction.find(Source);
    if(Unit==registerByFunction.end())return {};
    auto Found=Unit->second.find(Function);
    return Found==Unit->second.end()?ArrayRef<unsigned>():ArrayRef<unsigned>(Found->second);
  }
  std::map<std::string,CodeSymbol> codes;
  void read(StringRef Path){
    auto B=MemoryBuffer::getFile(Path);if(!B)reject("image catalog file");
    StringRef Bytes=(*B)->getBuffer();if(Bytes.consume_front("HGCAT1\n")){readBinary(Bytes);return;}
    auto J=json::parse(Bytes);if(!J){consumeError(J.takeError());reject("image catalog JSON");}
    directCallsOnly=J->getAsObject()->getBoolean("direct_calls_only").value_or(false);
    dispatcherImage=J->getAsObject()->getString("dispatcher_image").value_or("").str();
    if(auto *Owners=J->getAsObject()->getObject("dispatch_owners"))for(const auto &Pair:*Owners){
      auto Owner=Pair.second.getAsString();
      if(!Owner || dispatcherImage.empty())reject("indirect dispatch ownership contract");
      dispatchOwners.emplace(Pair.first.str(),Owner->str());
    }
    if(auto *E=J->getAsObject()->getArray("register_edges"))for(auto &V:*E){auto &O=*V.getAsObject();
      registerEdges.push_back({O.getString("source")->str(),O.getString("function")->str(),O.getString("target")->str(),O.getString("previous").value_or("").str(),O.getString("mode")->str(),(unsigned)*O.getInteger("line"),(unsigned)O.getInteger("argument").value_or(0),(unsigned)O.getInteger("offset").value_or(0),(unsigned)O.getInteger("result_bytes").value_or(0),O.getString("global").value_or("").str()});
    }
    StringMap<unsigned> Fields;
    if(auto *FieldValue=J->getAsObject()->get("code_fields")){
      auto *Names=FieldValue->getAsArray();
      if(!Names || Names->empty() || Names->size()>63)reject("image code field dictionary");
      for(const auto &Name:*Names){
        auto Key=Name.getAsString();
        if(!Key || !Fields.try_emplace(*Key,Fields.size()).second)reject("image code field dictionary");
      }
    }
    auto *A=J->getAsObject()->getArray("codes");if(!A)reject("image code catalog");
    std::map<uint32_t,std::string> Addresses;
    for(auto &V:*A){CodeRecord O(V,Fields);std::vector<ImageType> Args;
      auto Address=O.getInteger("address");
      if(!Address || *Address<0 || (uint64_t)*Address>UINT32_MAX)
        reject("guest code identity is not a 32-bit value");
      // Direct-only header definitions have no pointer identity assigned yet.
      // Zero is not an executable callback identity or permission to invent one.
      if(!*Address && O.getBoolean("address_taken").value_or(false))
        reject("addressable guest code identity must be nonzero");
      for(auto &T:*O.getArray("params"))Args.push_back(ImageType::read(T));
      CodeSymbol S{(uint32_t)*O.getInteger("address"),O.getString("key")->str(),O.getString("name")->str(),O.getString("source")->str(),O.getString("native")->str(),
        std::make_shared<ImageSignature>(ImageSignature{ImageType::read(*O.get("return")),std::move(Args),O.getBoolean("varargs").value_or(false)}),O.getBoolean("local").value_or(false),O.getBoolean("sign_return").value_or(false),O.getBoolean("address_taken").value_or(false),O.getBoolean("definition").value_or(false),O.getBoolean("coalesce").value_or(false),{}};
      S.used.push_back(true);
      S.returnsTwice=O.getBoolean("returns_twice").value_or(false);
      S.noReturn=O.getBoolean("noreturn").value_or(false);
      S.executable=O.getBoolean("executable").value_or(true);
      if(O.get("overlay_owner")){
        auto Owner=O.getInteger("overlay_owner");
        if(!Owner || *Owner<0 || (uint64_t)*Owner>UINT32_MAX)
          reject("invalid guest callback overlay owner");
        S.overlayOwner=*Owner;
      }
      S.returnHook=O.getString("return_hook").value_or("").str();
      if(auto *Arguments=O.getArray("return_arguments"))for(auto &V:*Arguments){
        auto Index=V.getAsInteger();if(!Index || *Index<0 || (uint64_t)*Index>=S.signature->params.size())reject("return hook argument index");
        S.returnArguments.push_back(*Index);
      }
      if(auto *U=O.getArray("used_flat"))for(auto &V:*U)S.used.push_back(V.getAsBoolean().value_or(true));
      if(codes.count(S.key))reject("duplicate guest code key: "+S.key);
      if(S.address){
        auto Prior=Addresses.find(S.address);
        if(Prior!=Addresses.end())reject("duplicate guest code identity: "+Prior->second+" / "+S.key);
        Addresses.emplace(S.address,S.key);
      }
      codes.emplace(S.key,std::move(S));
    }
    prepareIndexes();
  }
  void prepareIndexes(){
    registerByFunction.clear();callbackKeys.clear();
    for(unsigned I=0;I<registerEdges.size();++I){
      const auto &E=registerEdges[I];registerByFunction[E.source][E.function].push_back(I);
    }
    for(const auto &Pair:codes)if(Pair.second.addressTaken && Pair.second.executable)
      callbackKeys.push_back(Pair.first);
  }
  void readBinary(StringRef Bytes){
    auto Need=[&](uint64_t N){if(N>Bytes.size())reject("truncated binary image catalog");};
    auto U32=[&](){Need(4);uint32_t V=0;for(unsigned I=0;I<4;++I)V|=uint32_t(uint8_t(Bytes[I]))<<(8*I);Bytes=Bytes.drop_front(4);return V;};
    auto U64=[&](){uint64_t L=U32();return L|(uint64_t(U32())<<32);};
    auto Count=[&](unsigned Width){uint32_t N=U32();if(N>Bytes.size()/Width)reject("binary image table extent");return N;};
    uint32_t Flags=U32(),Dispatcher=U32();if(Flags>1)reject("binary image flags");directCallsOnly=Flags;
    std::vector<std::string> Strings;
    for(uint32_t N=Count(4);N;--N){uint32_t Size=U32();Need(Size);Strings.push_back(Bytes.take_front(Size).str());Bytes=Bytes.drop_front(Size);}
    auto Text=[&](uint32_t I)->const std::string&{if(I>=Strings.size())reject("binary image string index");return Strings[I];};
    dispatcherImage=Text(Dispatcher);
    std::vector<std::vector<uint32_t>> Lists;
    for(uint32_t N=Count(4);N;--N){std::vector<uint32_t> L;for(uint32_t K=Count(4);K;--K)L.push_back(U32());Lists.push_back(std::move(L));}
    auto List=[&](uint32_t I)->const std::vector<uint32_t>&{if(I>=Lists.size())reject("binary image list index");return Lists[I];};
    std::vector<ImageType> Types;
    std::vector<uint64_t> Weights;uint64_t Budget=Bytes.size();
    for(uint32_t N=Count(16);N;--N){
      uint32_t Kind=U32();uint64_t Extent=U64();const auto &Children=List(U32());
      if(Kind>ImageType::Struct)reject("binary image type kind");
      if((Kind==ImageType::Array && Children.size()!=1) ||
         (Kind!=ImageType::Array && Kind!=ImageType::Struct && !Children.empty()) ||
         (Kind==ImageType::Integer && (!Extent || Extent>IntegerType::MAX_INT_BITS)) ||
         (Kind!=ImageType::Integer && Kind!=ImageType::Array && Extent))reject("binary image type shape");
      ImageType T{ImageType::Kind(Kind),Extent};uint64_t Weight=1;
      for(uint32_t I:Children){if(I>=Types.size() || Weights[I]>Budget-std::min(Budget,Weight))reject("binary image type reference");Weight+=Weights[I];}
      if(Weight>Budget)reject("binary image type expansion");Budget-=Weight;
      for(uint32_t I:Children)T.children.push_back(Types[I]);
      Types.push_back(std::move(T));Weights.push_back(Weight);
    }
    auto TypeAt=[&](uint32_t I)->const ImageType&{if(I>=Types.size())reject("binary image type index");return Types[I];};
    std::vector<std::shared_ptr<const ImageSignature>> Signatures;
    for(uint32_t N=Count(12);N;--N){
      ImageSignature S{TypeAt(U32()),{},false};const auto &Params=List(U32());uint32_t Varargs=U32();if(Varargs>1)reject("binary image varargs");S.varargs=Varargs;
      for(uint32_t I:Params)S.params.push_back(TypeAt(I));
      Signatures.push_back(std::make_shared<ImageSignature>(std::move(S)));
    }
    std::map<uint32_t,std::string> Addresses;
    for(uint32_t N=Count(48);N;--N){
      CodeSymbol S{};S.address=U32();S.key=Text(U32());S.name=Text(U32());S.source=Text(U32());S.native=Text(U32());
      uint32_t Signature=U32(),F=U32();if(Signature>=Signatures.size() || F>255)reject("binary image code flags/signature");
      S.signature=Signatures[Signature];S.local=F&1;S.signReturn=F&2;S.addressTaken=F&4;S.definition=F&8;S.coalesce=F&16;
      S.returnsTwice=F&32;S.noReturn=F&64;S.executable=F&128;S.returnHook=Text(U32());
      for(uint32_t B:List(U32())){if(B>1)reject("binary image argument use");S.used.push_back(B);}
      if(S.used.empty() || !S.used.front())reject("binary image RAM argument use");
      for(uint32_t I:List(U32())){if(I>=S.signature->params.size())reject("return hook argument index");S.returnArguments.push_back(I);}
      uint64_t Owner=U64();if(Owner!=UINT64_MAX && Owner>UINT32_MAX)reject("invalid guest callback overlay owner");S.overlayOwner=Owner==UINT64_MAX?-1:int64_t(Owner);
      if(!S.address && S.addressTaken)reject("addressable guest code identity must be nonzero");
      if(codes.count(S.key))reject("duplicate guest code key: "+S.key);
      if(S.address && !Addresses.emplace(S.address,S.key).second)reject("duplicate guest code identity");
      codes.emplace(S.key,std::move(S));
    }
    for(uint32_t N=Count(40);N;--N){
      RegisterEdge E;E.source=Text(U32());E.function=Text(U32());E.target=Text(U32());E.previous=Text(U32());E.mode=Text(U32());E.global=Text(U32());
      E.line=U32();E.argument=U32();E.offset=U32();E.resultBytes=U32();registerEdges.push_back(std::move(E));
    }
    for(uint32_t N=Count(8);N;--N){std::string Key=Text(U32()),Owner=Text(U32());if(dispatcherImage.empty() || !dispatchOwners.emplace(Key,Owner).second)reject("indirect dispatch ownership contract");}
    if(!Bytes.empty())reject("trailing binary image bytes");
    prepareIndexes();
  }
};
static bool hasArgumentHomes(FunctionType *T){return T->isVarArg() && T->getNumParams()!=0;}
static FunctionType *guestSignature(FunctionType *T,LLVMContext &C){
  SmallVector<Type*> A{PointerType::getUnqual(C)};
  std::function<void(Type*)> Add=[&](Type *P){if(auto *X=dyn_cast<ArrayType>(P)){for(unsigned I=0;I<X->getNumElements();++I)Add(X->getElementType());}else A.push_back(valueType(P));};
  for(Type *P:T->params())Add(P);
  // Original MSL va_start takes the address of the last named argument. Native
  // ARM64 varargs do not have that layout. Pass one explicit guest home address.
  if(hasArgumentHomes(T))A.push_back(Type::getInt32Ty(C));
  return FunctionType::get(valueType(T->getReturnType()),A,T->isVarArg() && !hasArgumentHomes(T));
}
static void flattenValue(IRBuilder<> &B,Value *V,SmallVectorImpl<Value*> &Out){
  if(auto *A=dyn_cast<ArrayType>(V->getType()))for(unsigned I=0;I<A->getNumElements();++I)flattenValue(B,B.CreateExtractValue(V,{I}),Out);
  else Out.push_back(V);
}
static Value *rebuildArgument(IRBuilder<> &B,Type *T,Function::arg_iterator &A){
  if(auto *X=dyn_cast<ArrayType>(T)){
    Value *V=PoisonValue::get(valueType(T));
    for(unsigned I=0;I<X->getNumElements();++I)V=B.CreateInsertValue(V,rebuildArgument(B,X->getElementType(),A),{I});
    return V;
  }
  return &*A++;
}
static bool scalarCompatible(Type *From,Type *To){
  if(From==To)return true;
  return From->isIntegerTy() && To->isIntegerTy() && From->getIntegerBitWidth()<=32 && To->getIntegerBitWidth()<=32;
}
static Value *adaptScalar(IRBuilder<> &B,Value *V,Type *T,bool Sign=false){
  if(V->getType()==T)return V;
  if(!scalarCompatible(V->getType(),T))reject("incompatible guest call scalar "+typeText(V->getType())+" -> "+typeText(T));
  return Sign?B.CreateSExtOrTrunc(V,T):B.CreateZExtOrTrunc(V,T);
}
static Value *guestCall(IRBuilder<> &B,FunctionCallee Callee,ArrayRef<Value*> Args,Type *Return,bool SignReturn,bool Extra,const std::vector<bool> *Used=nullptr,bool Homes=false){
  SmallVector<Value*> Flat;for(Value *A:Args)flattenValue(B,A,Flat);Args=Flat;
  FunctionType *T=Callee.getFunctionType();
  if(Homes){
    unsigned Fixed=T->getNumParams()-2;
    if(Args.size()<Fixed+1)reject("missing fixed variadic argument: "+Callee.getCallee()->getName());
    SmallVector<Value*> Passed{Args[0]},Words;
    uint64_t Bytes=0;
    for(unsigned I=1;I<Args.size();++I){
      Value *V=I<=Fixed?adaptScalar(B,Args[I],T->getParamType(I)):Args[I];
      Type *K=V->getType();
      if(!K->isIntegerTy() && !K->isDoubleTy())reject("unsupported ARM32 argument home type");
      if(I>Fixed && K->isIntegerTy() && K->getIntegerBitWidth()<32)reject("unpromoted variadic integer");
      if(K->isIntegerTy() && K->getIntegerBitWidth()>64)reject("oversized ARM32 argument home");
      Bytes+=alignTo((K->getPrimitiveSizeInBits().getFixedValue()+7)/8,4);
      Words.push_back(V);if(I<=Fixed)Passed.push_back(V);
    }
    Value *Frame=runtime(B,*B.GetInsertBlock()->getModule(),"g32_frame_enter",B.getPtrTy(),{Args[0]});
    auto &M=*B.GetInsertBlock()->getModule();
    Value *Home=runtime(B,M,"g32_stack_alloc",B.getInt32Ty(),{Args[0],Frame,B.getInt64(Bytes),B.getInt32(4)});
    uint64_t Offset=0;
    for(Value *V:Words){
      unsigned Size=(V->getType()->getPrimitiveSizeInBits().getFixedValue()+7)/8;
      Value *P=runtime(B,M,"g32_resolve",B.getPtrTy(),{Args[0],B.CreateAdd(Home,B.getInt32(Offset)),B.getInt32(Size),B.getInt32(0)});
      B.CreateAlignedStore(V,P,Align(1));Offset+=alignTo(Size,4);
    }
    Passed.push_back(Home);Value *R=B.CreateCall(Callee,Passed);
    runtime(B,M,"g32_frame_leave",B.getVoidTy(),{Args[0],Frame});
    if(Return->isVoidTy())return R;
    if(T->getReturnType()->isVoidTy())reject("void variadic provider used as value");
    return adaptScalar(B,R,Return,SignReturn);
  }
  // Separately reconstructed original declarations may spell an ARM register
  // pair as two words. Reconstitute only complete, aligned 64-bit lanes for a
  // known definition; never extend one word or discard a high word.
  if(Extra && !T->isVarArg() && Args.size()>T->getNumParams()){
    SmallVector<Value*> Packed{Args[0]};unsigned Source=1,Lane=0;bool Valid=true;
    for(unsigned I=1;I<T->getNumParams();++I){
      Type *Want=T->getParamType(I);
      if(Source>=Args.size()){Valid=false;break;}
      if(Want->isIntegerTy(64) && Args[Source]->getType()->isIntegerTy(32)){
        if((Lane&1) || Source+1>=Args.size() || !Args[Source+1]->getType()->isIntegerTy(32)){Valid=false;break;}
        Value *Low=B.CreateZExt(Args[Source],Want),*High=B.CreateZExt(Args[Source+1],Want);
        Packed.push_back(B.CreateOr(Low,B.CreateShl(High,32)));Source+=2;Lane+=2;
      }else{
        if(!scalarCompatible(Args[Source]->getType(),Want)){Valid=false;break;}
        Packed.push_back(Args[Source++]);Lane+=Want->isIntegerTy(64)?2:1;
      }
    }
    if(Valid && Source==Args.size()){Flat=Packed;Args=Flat;}
  }
  if(Args.size()<T->getNumParams()){
    for(unsigned I=Args.size();I<T->getNumParams();++I){
      if(!Used || I>=Used->size() || (*Used)[I])reject("missing observable guest argument: "+Callee.getCallee()->getName()+" argument "+Twine(I-1));
      Flat.push_back(PoisonValue::get(T->getParamType(I)));
    }
    Args=Flat;
  }
  if(!T->isVarArg() && !Extra && Args.size()!=T->getNumParams())
    reject("guest call argument count: "+Callee.getCallee()->getName()+" got "+Twine(Args.size())+" expected "+Twine(T->getNumParams()));
  SmallVector<Value*> Passed;
  for(unsigned I=0;I<T->getNumParams();++I)Passed.push_back(adaptScalar(B,Args[I],T->getParamType(I)));
  if(T->isVarArg())for(unsigned I=T->getNumParams();I<Args.size();++I)Passed.push_back(Args[I]);
  Value *R=B.CreateCall(Callee,Passed);
  if(Return->isVoidTy())return R;
  if(T->getReturnType()->isVoidTy())reject("void guest provider used as value: "+Callee.getCallee()->getName());
  return adaptScalar(B,R,Return,SignReturn);
}
static json::Object argumentUse(Argument &Arg){
  bool Observed=false;json::Array Dependencies;std::set<Value*> Visited;
  std::function<void(Value*)> Walk=[&](Value *V){
    if(!Visited.insert(V).second)return;
    for(Use &U:V->uses()){
      auto *I=dyn_cast<Instruction>(U.getUser());if(!I){Observed=true;continue;}
      if(auto *Call=dyn_cast<CallBase>(I)){
        Function *F=directCallee(*Call);
        if(!F || F->isIntrinsic() || &U==&Call->getCalledOperandUse()){Observed=true;continue;}
        for(unsigned J=0;J<Call->arg_size();++J)if(Call->getArgOperand(J)==V)
          Dependencies.push_back(json::Object{{"function",symbolKey(*F)},{"argument",(int64_t)J}});
      }else if(isa<BinaryOperator,CastInst,GetElementPtrInst,SelectInst,PHINode,ICmpInst,FCmpInst,ExtractValueInst,InsertValueInst>(I))Walk(I);
      else Observed=true;
    }
  };Walk(&Arg);
  return json::Object{{"observed",Observed},{"dependencies",std::move(Dependencies)}};
}
static std::string dispatchType(Type *T){
  if(auto *A=dyn_cast<ArrayType>(T))return "["+std::to_string(A->getNumElements())+":"+dispatchType(A->getElementType())+"]";
  if(auto *S=dyn_cast<StructType>(T)){
    std::string Result="{";for(unsigned I=0;I<S->getNumElements();++I){if(I)Result+=",";Result+=dispatchType(S->getElementType(I));}
    return Result+"}";
  }
  return typeText(T);
}
static Function *indirectDispatcher(Module &Out,const Image &Img,const ABI &Interfaces,Module &Input,StringRef Prefix,FunctionType *Site,
    std::map<FunctionType*,Function*> &Cache){
  if(Img.directCallsOnly)reject("indirect call requires executable code catalog");
  if(Cache.count(Site))return Cache.at(Site);
  LLVMContext &C=Out.getContext();SmallVector<Type*> A{PointerType::getUnqual(C),Type::getInt32Ty(C)};
  for(unsigned I=1;I<Site->getNumParams();++I)A.push_back(Site->getParamType(I));
  auto Scalar=[](Type *T){return T->isIntegerTy() || T->isFloatingPointTy() || T->isPointerTy() || T->isVoidTy();};
  bool Eligible=Scalar(Site->getReturnType());for(Type *T:Site->params())Eligible&=Scalar(T);
  std::string Name="guest_indirect";bool Shared=!Img.dispatcherImage.empty() && Interfaces.calls.empty() && Eligible,Owner=true;
  if(Shared){
    std::string Key=dispatchType(Site->getReturnType());
    for(Type *T:Site->params())Key+="|"+dispatchType(T);
    auto Found=Img.dispatchOwners.find(Key);
    if(Found==Img.dispatchOwners.end())reject("missing indirect dispatch owner: "+Key);
    Owner=Found->second==Input.getSourceFileName();
    Name="guest32_dispatch_"+Img.dispatcherImage+"_";
    for(unsigned char Ch:Key){Name+="0123456789abcdef"[Ch>>4];Name+="0123456789abcdef"[Ch&15];}
    if(Out.getNamedValue(Name))reject("indirect dispatch symbol collision");
  }
  auto *F=Function::Create(FunctionType::get(Site->getReturnType(),A,false),
      Shared?GlobalValue::ExternalLinkage:GlobalValue::InternalLinkage,Name,Out);
  if(Shared && !Owner){Cache[Site]=F;return F;}
  Cache[Site]=F;auto *Entry=BasicBlock::Create(C,"entry",F),*Bad=BasicBlock::Create(C,"bad_signature_or_identity",F);
  IRBuilder<> B(Entry);auto *S=B.CreateSwitch(F->getArg(1),Bad);
  SmallVector<Value*> Values{F->getArg(0)};for(unsigned I=2;I<F->arg_size();++I)Values.push_back(F->getArg(I));
  for(const auto &Key:Img.callbackKeys){
    const CodeSymbol &K=Img.codes.at(Key);
    if(!K.definition && !Interfaces.calls.count(K.name))continue;
    FunctionType *T=guestSignature(K.type(C),C);
    unsigned Fixed=T->getNumParams()-(hasArgumentHomes(K.type(C))?1:0);
    if(Values.size()<Fixed)continue;
    if(!Site->getReturnType()->isVoidTy() && !scalarCompatible(T->getReturnType(),Site->getReturnType()))continue;
    bool Match=true;for(unsigned I=0;I<Fixed;++I)if(!scalarCompatible(Values[I]->getType(),T->getParamType(I)))Match=false;
    if(!Match)continue;
    auto *Case=BasicBlock::Create(C,"code_"+Twine(K.address),F);S->addCase(B.getInt32(K.address),Case);
    IRBuilder<> D(Case);
    Value *R=nullptr;
    auto Boundary=Interfaces.calls.find(K.name);
    if(!K.local && Boundary!=Interfaces.calls.end()){
      if(K.overlayOwner>=0)reject("overlay callback cannot use a native boundary: "+K.name);
      if(Values.size()!=Boundary->second.args.size()+1)reject("indirect native boundary shape");
      R=bridgeCall(D,Out,Values[0],Boundary->second,ArrayRef<Value*>(Values).drop_front());
      if(!Site->getReturnType()->isVoidTy())R=adaptScalar(D,R,Site->getReturnType(),K.signReturn);
    }else{
      auto Target=Out.getOrInsertFunction(K.native,T);
      if(K.overlayOwner>=0)
        runtime(D,Out,"g32_check_code_image",D.getVoidTy(),
          {Values[0],D.getInt32(K.address),D.getInt32(K.overlayOwner),Target.getCallee()});
      // Address-taken local functions have globally unique generated identities.
      // Their guest-ABI entry must remain bindable by a peer image dispatcher.
      R=guestCall(D,Target,Values,Site->getReturnType(),K.signReturn,true,nullptr,hasArgumentHomes(K.type(C)));
    }
    if(Site->getReturnType()->isVoidTy())D.CreateRetVoid();else D.CreateRet(R);
  }
  IRBuilder<> D(Bad);runtime(D,Out,"g32_bad_code",D.getVoidTy(),{F->getArg(0),F->getArg(1)});D.CreateUnreachable();
  return F;
}
static Value *constantValue(Value *X,IRBuilder<> &B,const DataLayout &DL,
    std::map<const Value*,Value*> &Values,const Image &Img,std::map<const GlobalVariable*,GlobalVariable*> &External){
  if(Values.count(X))return Values.at(X);
  if(auto *G=dyn_cast<GlobalVariable>(X)){
    if(External.count(G))return B.CreateLoad(B.getInt32Ty(),External.at(G));
  }
  if(auto *F=dyn_cast<Function>(X)){
    auto I=Img.codes.find(symbolKey(*F));if(I==Img.codes.end())reject("missing guest code identity: "+F->getName());
    if(!I->second.definition && !I->second.nativeBoundary){
      // A declaration is not proof that a code coordinate exists. In particular
      // linker absolute symbols written as functions must not become invented
      // callback IDs. Retain a genuine unresolved coordinate until its owning
      // original provider or linker contract supplies it.
      Module &M=*B.GetInsertBlock()->getModule();std::string Name="guest32_code_address_"+F->getName().str();
      auto *Coordinate=M.getNamedGlobal(Name);
      if(!Coordinate)Coordinate=new GlobalVariable(M,B.getInt32Ty(),true,GlobalValue::ExternalLinkage,nullptr,Name);
      return B.CreateLoad(B.getInt32Ty(),Coordinate);
    }
    if(!I->second.address)reject("addressable guest code identity must be nonzero");
    return B.getInt32(I->second.address);
  }
  if(isa<ConstantPointerNull>(X))return B.getInt32(0);
  if(isa<ConstantInt,ConstantFP>(X))return X;
  if(isa<UndefValue>(X))return UndefValue::get(valueType(X->getType()));
  if(isa<PoisonValue>(X))return PoisonValue::get(valueType(X->getType()));
  if(isa<ConstantAggregateZero>(X))return Constant::getNullValue(valueType(X->getType()));
  if(auto *K=dyn_cast<Constant>(X);K && K->getType()->isAggregateType()){
    Type *T=K->getType();Value *Result=PoisonValue::get(valueType(T));
    unsigned Count=isa<StructType>(T)?cast<StructType>(T)->getNumElements():cast<ArrayType>(T)->getNumElements();
    for(unsigned I=0;I<Count;++I)Result=B.CreateInsertValue(Result,constantValue(K->getAggregateElement(I),B,DL,Values,Img,External),{I});
    return Result;
  }
  if(auto *E=dyn_cast<ConstantExpr>(X)){
    Value *A=constantValue(E->getOperand(0),B,DL,Values,Img,External);
    if(auto *G=dyn_cast<GEPOperator>(E)){
      APInt Offset(32,0);if(!G->accumulateConstantOffset(DL,Offset))reject("nonconstant constant GEP");
      return B.CreateAdd(A,B.getInt32(Offset.getZExtValue()));
    }
    Type *T=valueType(E->getType());
    if(E->getOpcode()==Instruction::IntToPtr || E->getOpcode()==Instruction::PtrToInt)return B.CreateZExtOrTrunc(A,T);
    if(Instruction::isCast(E->getOpcode()))return A->getType()==T?A:B.CreateCast((Instruction::CastOps)E->getOpcode(),A,T);
    if(E->getNumOperands()==2)return B.CreateBinOp((Instruction::BinaryOps)E->getOpcode(),A,constantValue(E->getOperand(1),B,DL,Values,Img,External));
  }
  reject("unmapped SSA/constant value");
}
static void initializeConstant(IRBuilder<> &B,Module &Out,const DataLayout &DL,Value *Base,uint32_t Offset,Constant *K,
    std::map<const Value*,Value*> &Values,const Image &Img,std::map<const GlobalVariable*,GlobalVariable*> &External){
  Type *T=K->getType();
  // The owning initializer has already zeroed the entire original object,
  // including padding. Do not emit a second resolver/store for every zero byte.
  if(K->isNullValue())return;
  if(auto *Data=dyn_cast<ConstantDataSequential>(K)){
    SmallVector<uint8_t> Bytes;
    for(unsigned I=0;I<Data->getNumElements();++I){
      Constant *E=Data->getElementAsConstant(I);APInt Bits;
      if(auto *N=dyn_cast<ConstantInt>(E))Bits=N->getValue();
      else if(auto *N=dyn_cast<ConstantFP>(E))Bits=N->getValueAPF().bitcastToAPInt();
      else reject("unsupported constant data element");
      unsigned Size=DL.getTypeAllocSize(E->getType()).getFixedValue();
      Bits=Bits.zextOrTrunc(Size*8);
      for(unsigned J=0;J<Size;++J)Bytes.push_back((uint8_t)Bits.extractBitsAsZExtValue(8,J*8));
    }
    auto *Template=ConstantDataArray::get(Out.getContext(),Bytes);
    auto *Storage=new GlobalVariable(Out,Template->getType(),true,GlobalValue::PrivateLinkage,Template,"guest_initializer_bytes");
    Value *Dest=runtime(B,Out,"g32_resolve",B.getPtrTy(),{Base,B.getInt32(Offset),B.getInt32(Bytes.size()),B.getInt32(0)});
    B.CreateMemCpy(Dest,Align(1),Storage,Align(1),Bytes.size());return;
  }
  if(auto *S=dyn_cast<StructType>(T)){
    for(unsigned I=0;I<S->getNumElements();++I)initializeConstant(B,Out,DL,Base,Offset+DL.getStructLayout(S)->getElementOffset(I),K->getAggregateElement(I),Values,Img,External);
  } else if(auto *A=dyn_cast<ArrayType>(T)){
    for(unsigned I=0;I<A->getNumElements();++I)initializeConstant(B,Out,DL,Base,Offset+I*DL.getTypeAllocSize(A->getElementType()).getFixedValue(),K->getAggregateElement(I),Values,Img,External);
  } else {
    Value *P=runtime(B,Out,"g32_resolve",B.getPtrTy(),{Base,B.getInt32(Offset),B.getInt32(DL.getTypeStoreSize(T).getFixedValue()),B.getInt32(0)});
    B.CreateAlignedStore(constantValue(K,B,DL,Values,Img,External),P,Align(1));
  }
}
