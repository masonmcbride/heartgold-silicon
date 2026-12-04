// Evidence-driven native address transports and registered table views.
// SPDX-License-Identifier: MIT
#include "native_semantics.h"
#include "llvm/ADT/SmallPtrSet.h"
#include "llvm/Analysis/AssumptionCache.h"
#include "llvm/Analysis/LazyValueInfo.h"
#include "llvm/Analysis/ValueTracking.h"
#include "llvm/IR/Constants.h"
#include "llvm/IR/ConstantRange.h"
#include "llvm/IR/Dominators.h"
#include "llvm/IR/IRBuilder.h"
#include "llvm/IR/InstIterator.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/Operator.h"
#include "llvm/IR/CFG.h"
#include "llvm/IR/GlobalAlias.h"
#include <map>
#include <set>
using namespace llvm;
namespace {
bool zero(Value *v) { auto *c=dyn_cast<ConstantInt>(v);return c && c->isZero(); }
// A pointer-typed leaf alone is insufficient: inttoptr is used for MMIO and
// guest identities. Never recover high bits from those numeric domains.
bool nativeRoot(Value *v, SmallPtrSetImpl<Value*> &seen,const std::set<std::string> *globals) {
 if(!seen.insert(v).second)return true;
 if(!v->getType()->isPointerTy()||v->getType()->getPointerAddressSpace()!=0)return false;
 // Pointer-typed loads can be raw serialized views. Their representation needs
 // the connected storage proof; a typed load alone cannot establish it.
 if(isa<LoadInst>(v))return false;
 if(auto *g=dyn_cast<GlobalVariable>(v))return
  (!g->isDeclaration()&&!g->isExternallyInitialized())||(globals&&globals->count(g->getName().str()));
 if(auto *a=dyn_cast<GlobalAlias>(v))return nativeRoot(a->getAliasee(),seen,globals);
 if(isa<IntToPtrInst>(v))return false;
 if(auto *c=dyn_cast<ConstantExpr>(v))if(c->getOpcode()==Instruction::IntToPtr)return false;
 if(auto *g=dyn_cast<GEPOperator>(v))return nativeRoot(g->getPointerOperand(),seen,globals);
 if(auto *p=dyn_cast<PHINode>(v)) {
  for(auto &x:p->incoming_values())if(!nativeRoot(x,seen,globals))return false;
  return true;
 }
 if(auto *s=dyn_cast<SelectInst>(v))return nativeRoot(s->getTrueValue(),seen,globals)&&nativeRoot(s->getFalseValue(),seen,globals);
 if(auto *c=dyn_cast<BitCastOperator>(v))return nativeRoot(c->getOperand(0),seen,globals);
 // Function/code identities are governed by the existing callback ABI rules.
 if(auto *c=dyn_cast<CallBase>(v))return c->getCalledFunction()!=nullptr;
 return isa<Argument>(v)||isa<AllocaInst>(v)||isa<ConstantPointerNull>(v);
}
struct Transport {
 const std::set<std::string> *globals;
 explicit Transport(const std::set<std::string> *globals=nullptr):globals(globals) {}
 SmallPtrSet<Value*,32> nodes;
 bool root=false, narrow=false;
 std::string reason;
 bool visit(Value *v) {
  if(!nodes.insert(v).second)return true;
  if(zero(v))return true;
  if(auto *c=dyn_cast<PtrToIntOperator>(v)) {
   if(!c->getType()->isIntegerTy(32)&&!c->getType()->isIntegerTy(64)) {reason="subword pointer observation is not a native address transport";return false;}
   SmallPtrSet<Value*,32> seen;
   if(!nativeRoot(c->getPointerOperand(),seen,globals)){reason="native-address leaf has no storage/ABI proof (numeric, MMIO, code or external symbol)";return false;}
   root=true;narrow|=c->getType()->getIntegerBitWidth()<64;return true;
  }
  if(auto *c=dyn_cast<CastInst>(v)) {
   if(c->isIntegerCast()) {
    if((!c->getType()->isIntegerTy(32)&&!c->getType()->isIntegerTy(64))||
       (!c->getOperand(0)->getType()->isIntegerTy(32)&&!c->getOperand(0)->getType()->isIntegerTy(64))) {
     reason="subword or extended integer representation needs a separate domain proof";return false;
    }
    narrow|=c->getType()->getIntegerBitWidth()<64;
    return visit(c->getOperand(0));
   }
  }
  if(auto *p=dyn_cast<PHINode>(v)) {
   for(auto &x:p->incoming_values())if(!visit(x))return false;
   return true;
  }
  if(auto *s=dyn_cast<SelectInst>(v))return visit(s->getTrueValue())&&visit(s->getFalseValue());
  reason=isa<BinaryOperator>(v)?"integer arithmetic needs an address-domain and overflow proof":
         isa<LoadInst>(v)?"memory transport needs a connected storage/alias proof":
         isa<CallBase>(v)?"call result needs an authoritative native ABI summary":
         "scalar or unknown transport leaf";
  return false;
 }
};
Value *recover(Value *v,std::map<Value*,Value*> &values) {
 if(auto it=values.find(v);it!=values.end())return it->second;
 auto *ptr=PointerType::getUnqual(v->getContext());
 if(zero(v))return ConstantPointerNull::get(ptr);
 if(auto *c=dyn_cast<PtrToIntOperator>(v))return c->getPointerOperand();
 if(auto *c=dyn_cast<CastInst>(v))return recover(c->getOperand(0),values);
 if(auto *p=dyn_cast<PHINode>(v)) {
  auto *n=PHINode::Create(ptr,p->getNumIncomingValues(),"native.address",p);
  values[v]=n;
  for(unsigned j=0;j<p->getNumIncomingValues();++j)n->addIncoming(recover(p->getIncomingValue(j),values),p->getIncomingBlock(j));
  return n;
 }
 auto *s=cast<SelectInst>(v);IRBuilder<> b(s);
 auto *a=recover(s->getTrueValue(),values),*c=recover(s->getFalseValue(),values);
 return values[v]=b.CreateSelect(s->getCondition(),a,c,"native.address");
}
json::Object site(Instruction &i,unsigned ordinal,StringRef rule) {
 std::string ir;raw_string_ostream out(ir);i.print(out);
 return json::Object{{"function",i.getFunction()->getName().str()},
  {"instruction",int64_t(ordinal)},{"ir",ir},{"rule",rule.str()},{"version",1}};
}
// Collect pointer and scalar leaves in the actual frontend's record type.
// Reject target-dependent integer types and packed/vector/opaque aggregates.
bool leaves(Type *t,const DataLayout &dl,uint64_t base,std::map<uint64_t,Type*> &out) {
 if(t->isPointerTy() || t->isIntegerTy(8) || t->isIntegerTy(16) || t->isIntegerTy(32)) {
  out[base]=t;return true;
 }
 if(auto *s=dyn_cast<StructType>(t)) {
  if(s->isOpaque()||s->isPacked())return false;
  auto *l=dl.getStructLayout(s);
  for(unsigned j=0;j<s->getNumElements();++j)if(!leaves(s->getElementType(j),dl,base+l->getElementOffset(j),out))return false;
  return true;
 }
 if(auto *a=dyn_cast<ArrayType>(t)) {
  if(a->getNumElements()>4096)return false;
  for(uint64_t j=0;j<a->getNumElements();++j)if(!leaves(a->getElementType(),dl,base+j*dl.getTypeAllocSize(a->getElementType()),out))return false;
  return true;
 }
 return false;
}
// Exact finite affine form, with source signed-overflow guarantees. An
// unflagged modular multiplication must remain an original-width operation.
struct Affine { Value *index=nullptr;uint64_t offset=0;bool valid=false; };
Affine affine(Value *v,uint64_t stride) {
 if(auto *c=dyn_cast<ConstantInt>(v))return c->getBitWidth()<=64?Affine{nullptr,c->getZExtValue(),true}:Affine{};
 if(auto *c=dyn_cast<SExtInst>(v))return affine(c->getOperand(0),stride);
 if(auto *b=dyn_cast<BinaryOperator>(v)) {
  if(b->getOpcode()==Instruction::Add && b->hasNoSignedWrap()) {
   for(unsigned j=0;j<2;++j)if(auto *c=dyn_cast<ConstantInt>(b->getOperand(j))) {
    if(c->isNegative()||c->getBitWidth()>64)return {};
    auto a=affine(b->getOperand(1-j),stride);
    if(UINT64_MAX-a.offset<c->getZExtValue())return {};
    a.offset+=c->getZExtValue();return a;
   }
  }
  if(b->getOpcode()==Instruction::Mul && b->hasNoSignedWrap())
   for(unsigned j=0;j<2;++j)if(auto *c=dyn_cast<ConstantInt>(b->getOperand(j)))
    if(c->equalsInt(stride))return {b->getOperand(1-j),0,true};
  if(b->getOpcode()==Instruction::Shl && b->hasNoSignedWrap())
   if(auto *c=dyn_cast<ConstantInt>(b->getOperand(1)))
    if(c->getZExtValue()<63 && (uint64_t(1)<<c->getZExtValue())==stride)return {b->getOperand(0),0,true};
 }
 return {};
}
bool typedConsumers(Value *v,Type *record,Type *leaf,SmallPtrSetImpl<Value*> &seen) {
 if(!seen.insert(v).second)return true;
 if(v->use_empty())return false;
 for(auto *u:v->users()) {
  if(auto *l=dyn_cast<LoadInst>(u)) {
   if(l->getPointerOperand()!=v || l->getType()!=leaf || l->isAtomic()||l->isVolatile())return false;
  }else if(auto *g=dyn_cast<GetElementPtrInst>(u)) {
   if(g->getSourceElementType()!=record || g->getPointerOperand()!=v)return false;
   // Typed record indexing is already native. Retain its range/field semantics.
  }else return false;
 }
 return true;
}
} // namespace

json::Array nativeSemanticRules(Module &m,const json::Array &tables,const json::Array &globalFacts,bool apply) {
 json::Array rows;
 std::set<std::string> globals;for(auto &v:globalFacts)globals.insert(v.getAsString()->str());
 std::map<std::string,const json::Object*> contracts;
 for(auto &t:tables)if(auto *o=t.getAsObject()) {
  auto name=o->getString("symbol")->str();
  if(contracts.count(name))contracts[name]=nullptr;else contracts[name]=o;
 }
 const auto &dl=m.getDataLayout();
 // Original ARM32 ABI. Leaf restrictions below exclude long/enum/vector or
 // packed-layout guesses; storage contracts must independently agree.
 DataLayout arm("e-p:32:32-i64:64-v128:64:128-a:0:32-n32-S64");
 for(auto &f:m)if(!f.isDeclaration()) {
  AssumptionCache ac(f);LazyValueInfo lvi(&f,&ac);
  SmallVector<Instruction*> work;for(auto &i:instructions(f))work.push_back(&i);
  unsigned ordinal=0;
  for(auto *i:work) {
   ++ordinal;
   if(auto *c=dyn_cast<IntToPtrInst>(i)) {
    Transport t(&globals);bool proved=t.visit(c->getOperand(0))&&t.root&&t.narrow;
    // Numeric inttoptr constants are identities, not failed native transports.
    if(!t.root && (isa<Constant>(c->getOperand(0))||isa<Argument>(c->getOperand(0))))continue;
    auto row=site(*i,ordinal,"R1");row["domain"]=proved?"native-pointer":"unknown";
    row["status"]=proved?"transformed":"blocked";
    row["reason"]=proved?"native roots; casts/PHI/select/null only; integer observations retained":
       (t.reason.empty()?"no proved loss of native pointer bits":t.reason);
    if(proved&&apply) {
     std::map<Value*,Value*> values;auto *v=recover(c->getOperand(0),values);
     c->replaceAllUsesWith(v); // Retain original nodes for unrelated low-bit observers.
    }
    rows.push_back(std::move(row));
   }
   auto *g=dyn_cast<GetElementPtrInst>(i);
   if(!g)continue;
   auto *global=dyn_cast<GlobalVariable>(g->getPointerOperand()->stripPointerCasts());
   if(!global)continue;
   auto found=contracts.find(global->getName().str());
   if(found==contracts.end()) {
    if(!g->getSourceElementType()->isIntegerTy(8))continue;
    std::map<uint64_t,Type*> ls;
    if(!leaves(global->getValueType(),dl,0,ls)||!llvm::any_of(ls,[](auto &v){return v.second->isPointerTy();}))continue;
    auto row=site(*i,ordinal,"R2");row["owner"]=global->getName().str();row["domain"]="unknown-table";
    row["status"]="blocked";row["reason"]="pointer-bearing storage has no validated original/native registry contract";
    rows.push_back(std::move(row));continue;
   }
   if(!found->second||global->hasLocalLinkage()) {
    auto row=site(*i,ordinal,"R2");row["owner"]=global->getName().str();row["domain"]="unknown-table";
    row["status"]="blocked";row["reason"]="storage identity is ambiguous or locally shadows a registered provider";
    rows.push_back(std::move(row));continue;
   }
   auto &contract=*found->second;
   auto row=site(*i,ordinal,"R2");row["owner"]=global->getName().str();row["domain"]="native-table";
   row["status"]="blocked";
   auto prove=[&]()->std::string {
    auto *a=dyn_cast<ArrayType>(global->getValueType());
    if(!a||!a->getNumElements()||a->getNumElements()>4096)return "storage declaration is not a bounded typed array";
    auto *record=a->getElementType();
    std::map<uint64_t,Type*> oldLeaves,newLeaves;
    if(!leaves(a,arm,0,oldLeaves)||!leaves(a,dl,0,newLeaves))return "record contains unsupported or target-dependent leaves";
    if(int64_t(arm.getTypeAllocSize(a))!=contract.getInteger("source_size"))return "original type extent disagrees with registered storage";
    if(int64_t(dl.getTypeAllocSize(a))!=contract.getInteger("native_size"))return "native type extent disagrees with registered storage";
    auto pointers=[](auto &ls){std::set<int64_t> r;for(auto &[o,t]:ls)if(t->isPointerTy())r.insert(o);return r;};
    auto positions=[](const json::Array *a){std::set<int64_t> r;if(a)for(auto &v:*a)r.insert(*v.getAsInteger());return r;};
    if(pointers(oldLeaves)!=positions(contract.getArray("source_pointers"))||pointers(newLeaves)!=positions(contract.getArray("native_pointers")))return "pointer slots (including null) disagree with storage contract";
    auto translate=[&](uint64_t offset) {
     uint64_t target=offset;
     for(auto p:pointers(oldLeaves))if(uint64_t(p)<offset)target+=4;
     if(auto *insertions=contract.getArray("insertions"))for(auto &v:*insertions) {
      auto &o=*v.getAsObject();if(uint64_t(*o.getInteger("offset"))<=offset)target+=*o.getInteger("bytes");
     }
     return target;
    };
    auto nativeLeaf=newLeaves.begin();
    for(auto &[offset,t]:oldLeaves) {
     if(nativeLeaf==newLeaves.end()||nativeLeaf->second!=t||translate(offset)!=nativeLeaf->first)return "scalar/pointer field correspondence disagrees with registered insertions";
     if(!t->isPointerTy()) {
      auto width=arm.getTypeStoreSize(t).getFixedValue();
      if(translate(offset+width-1)!=nativeLeaf->first+width-1)return "registered insertion splits a scalar field";
     }
     ++nativeLeaf;
    }
    uint64_t oldStride=arm.getTypeAllocSize(record),newStride=dl.getTypeAllocSize(record);
    row["original_stride"]=int64_t(oldStride);row["native_stride"]=int64_t(newStride);
    if(g->getSourceElementType()==a) {
     row["status"]="already-correct";
     return "typed native array indexing agrees with registered storage; no representation rewrite required (range/lifetime not certified)";
    }
    if(!g->getSourceElementType()->isIntegerTy(8)||g->getNumIndices()!=1)return "consumer is neither typed array indexing nor a supported byte view";
    if(oldStride==newStride){row["status"]="already-correct";return "selected record stride is already native; no rewrite required";}
    auto expression=affine(g->idx_begin()->get(),oldStride);
    if(!expression.valid)return "offset needs a proved affine record index and nonmodular arithmetic";
    if(!expression.index)return "constant byte coordinate needs original-versus-native source provenance; equal offsets are not evidence";
    uint64_t field=expression.offset%oldStride,extra=expression.offset/oldStride;
    std::map<uint64_t,Type*> oldRecord,newRecord;
    leaves(record,arm,0,oldRecord);leaves(record,dl,0,newRecord);
    auto leaf=oldRecord.find(field);
    if(leaf==oldRecord.end())return "byte offset does not select a declared field";
    auto target=newRecord.begin();auto original=oldRecord.begin();
    while(original->first!=field){++original;++target;}
    SmallPtrSet<Value*,32> seen;
    if(!typedConsumers(g,field==0?record:nullptr,leaf->second,seen))return "raw alias escapes beyond typed record/field consumers";
    if(expression.index) {
     if(!expression.index->getType()->isIntegerTy()||expression.index->getType()->getIntegerBitWidth()>64)return "unsupported index width";
     auto range=lvi.getConstantRange(expression.index,g,false);
     if(range.isEmptySet()||range.getSignedMin().isNegative()||
        range.getSignedMax().getZExtValue()>=a->getNumElements()||
        extra>=a->getNumElements()-range.getSignedMax().getZExtValue())return "record index bounds are not proved";
    }else if(extra>=a->getNumElements())return "constant record index outside storage";
    row["original_field_offset"]=int64_t(field);row["native_field_offset"]=int64_t(target->first);
    row["status"]="transformed";
    if(apply) {
     IRBuilder<> b(g);auto *i64=b.getInt64Ty();Value *index=b.getInt64(extra);
     if(expression.index)index=b.CreateAdd(b.CreateSExtOrTrunc(expression.index,i64),index);
     auto *address=b.CreateGEP(a,global,{b.getInt64(0),index},"native.record");
     if(target->first)address=b.CreateGEP(b.getInt8Ty(),address,b.getInt64(target->first),"native.field");
     g->replaceAllUsesWith(address);
    }
    return "registered storage, ARM32/native leaf layouts, typed consumer and bounded affine index agree";
   };
   row["reason"]=prove();rows.push_back(std::move(row));
  }
 }
 return rows;
}

namespace {
Value *uncast(Value *v) {
 while(auto *c=dyn_cast<CastInst>(v)) {
  if(!c->isIntegerCast())break;v=c->getOperand(0);
 }
 return v;
}
// A service's cancellation proof refers to typed paths, not native byte offsets.
bool fieldAddress(Value *v,Value *owner,StringRef type,unsigned field) {
 auto *g=dyn_cast<GetElementPtrInst>(v);
 if(!g||g->getPointerOperand()!=owner||g->getNumIndices()!=2)return false;
 auto *s=dyn_cast<StructType>(g->getSourceElementType());
 if(!s||s->getName()!=type)return false;
 auto idx=g->idx_begin();auto *a=dyn_cast<ConstantInt>(idx->get());++idx;
 auto *b=dyn_cast<ConstantInt>(idx->get());return a&&a->isZero()&&b&&b->equalsInt(field);
}
bool complementKey(Value *v,Value *key) {
 auto *x=dyn_cast<BinaryOperator>(uncast(v));
 if(!x||x->getOpcode()!=Instruction::Xor)return false;
 for(unsigned j=0;j<2;++j)if(auto *c=dyn_cast<ConstantInt>(x->getOperand(j)))if(c->isMinusOne()) {
  auto *shift=dyn_cast<BinaryOperator>(uncast(x->getOperand(1-j)));
  if(!shift||shift->getOpcode()!=Instruction::Shl)return false;
  auto *one=dyn_cast<ConstantInt>(shift->getOperand(0));
  return one&&one->isOne()&&uncast(shift->getOperand(1))==key;
 }
 return false;
}
bool cancellation(Function &f,const json::Object &effect) {
 auto *proof=effect.getObject("cancel_before_destroy");if(!proof)return true;
 auto ownerIndex=effect.getInteger("owner_argument"),keyIndex=effect.getInteger("key_argument");
 if(!ownerIndex||!keyIndex||unsigned(*ownerIndex)>=f.arg_size()||unsigned(*keyIndex)>=f.arg_size())return false;
 auto *owner=f.getArg(*ownerIndex),*key=f.getArg(*keyIndex);
 auto type=proof->getString("type");auto field=proof->getInteger("mask_field");
 auto release=proof->getString("release");if(!type||!field||!release)return false;
 SmallVector<StoreInst*> cancels;
 for(auto &i:instructions(f))if(auto *s=dyn_cast<StoreInst>(&i)) {
  if(s->isAtomic()||s->isVolatile()||!fieldAddress(s->getPointerOperand(),owner,*type,*field))continue;
  auto *b=dyn_cast<BinaryOperator>(uncast(s->getValueOperand()));
  if(!b||b->getOpcode()!=Instruction::And)continue;
  for(unsigned j=0;j<2;++j)if(auto *l=dyn_cast<LoadInst>(uncast(b->getOperand(j))))
   if(fieldAddress(l->getPointerOperand(),owner,*type,*field)&&complementKey(b->getOperand(1-j),key))cancels.push_back(s);
 }
 if(cancels.empty())return false;
 // Dominance alone is insufficient if an intervening store or callback can
 // reinstate the pending bit. Unknown effects cannot validate this boundary.
 for(auto &i:instructions(f)) {
  if(auto *c=dyn_cast<CallBase>(&i)) {
   auto *d=c->getCalledFunction();if(!d||d->getName()!=*release)return false;
  }
  if(auto *s=dyn_cast<StoreInst>(&i)) {
   if(llvm::is_contained(cancels,s))continue;
   if(getUnderlyingObject(s->getPointerOperand())!=owner)continue;
   Value *address=s->getPointerOperand();bool separate=false;
   while(auto *g=dyn_cast<GetElementPtrInst>(address)) {
    if(g->getPointerOperand()==owner) {
     auto *record=dyn_cast<StructType>(g->getSourceElementType());
     if(record&&record->getName()==*type&&g->getNumIndices()==2) {
      auto idx=g->idx_begin();auto *z=dyn_cast<ConstantInt>(idx->get());++idx;
      auto *n=dyn_cast<ConstantInt>(idx->get());
      separate=z&&z->isZero()&&n&&!n->equalsInt(*field);
     }
     break;
    }
    address=g->getPointerOperand();
   }
   if(!separate)return false;
  }
 }
 DominatorTree dt(f);bool sawRelease=false;
 for(auto &i:instructions(f)) {
  bool boundary=isa<ReturnInst>(i);
  if(auto *c=dyn_cast<CallBase>(&i))if(auto *d=c->getCalledFunction())
   if(d->getName()==*release){boundary=true;sawRelease=true;}
  if(boundary&&!llvm::any_of(cancels,[&](StoreInst *s){return dt.dominates(s,&i);}))return false;
 }
 return sawRelease;
}
std::string valueText(Value *v) {
 std::string s;raw_string_ostream o(s);v->printAsOperand(o,false);return s;
}
}

json::Array nativeResourceRules(Module &m,const json::Array &effects) {
 std::map<std::string,const json::Object*> summaries;
 for(auto &v:effects)if(auto *s=v.getAsObject())summaries[s->getString("function")->str()]=s;
 json::Array rows;
 for(auto &f:m)if(!f.isDeclaration()) {
  if(auto found=summaries.find(f.getName().str());found!=summaries.end())
   if(found->second->getObject("cancel_before_destroy")) {
    auto row=site(*f.getEntryBlock().begin(),0,"R5");row["effect"]="cancel-before-destroy";
    bool valid=cancellation(f,*found->second);row["status"]=valid?"validated":"rejected";
    row["reason"]=valid?"matching owner/key mask cancellation dominates every release and return, including the null-resource path":
                              "required owner/key cancellation does not dominate every release and return";
    rows.push_back(std::move(row));
   }
  struct Event {CallBase *call;const json::Object *summary;Value *owner,*key;unsigned ordinal;};
  SmallVector<Event> events;unsigned ordinal=0;
  for(auto &i:instructions(f)) {
   ++ordinal;auto *c=dyn_cast<CallBase>(&i);if(!c)continue;
   auto *d=c->getCalledFunction();if(!d)continue;
   auto found=summaries.find(d->getName().str());if(found==summaries.end())continue;
   auto &s=*found->second;auto owner=s.getInteger("owner_argument"),key=s.getInteger("key_argument");
   if(!owner||*owner<0||unsigned(*owner)>=c->arg_size())continue;
   Value *k=nullptr;if(key&&*key>=0&&unsigned(*key)<c->arg_size())k=uncast(c->getArgOperand(*key));
   events.push_back({c,&s,c->getArgOperand(*owner)->stripPointerCasts(),k,ordinal});
  }
  DominatorTree dt(f);
  for(auto &e:events) {
   auto kind=*e.summary->getString("effect");
   auto row=site(*e.call,e.ordinal,kind=="external-view"?"R6":"R5");
   row["effect"]=kind.str();row["callee"]=e.call->getCalledFunction()->getName().str();
   row["owner"]=valueText(e.owner);if(e.key)row["key"]=valueText(e.key);
   row["domain"]=e.summary->getString("domain")->str();
   row["status"]="obligation";
   row["reason"]=kind=="external-view"?"raw unpack boundary: input extent, asset type, native-view ownership and transitive consumers require proof":
                 "event indexed; incoming owner lifetime and asynchronous/callback ordering remain obligations";
   if(kind=="schedule") {
    Event *previous=nullptr;
    for(auto &p:events)if(&p!=&e&&p.owner==e.owner&&p.key==e.key&&dt.dominates(p.call,e.call))
     if(!previous||dt.dominates(previous->call,p.call))previous=&p;
    if(previous) {
     auto prior=*previous->summary->getString("effect");
     if(prior=="destroy") {
      row["status"]="violation";
      row["reason"]="schedule follows a dominating destroy of the same owner/key; cancellation at destruction cannot legalize this producer";
      row["previous_instruction"]=int64_t(previous->ordinal);
      // An unknown intervening owner consumer can reacquire or transfer it.
      for(auto &i:instructions(f))if(auto *c=dyn_cast<CallBase>(&i))
       if(c!=previous->call&&c!=e.call&&dt.dominates(previous->call,c)&&dt.dominates(c,e.call)) {
        auto *d=c->getCalledFunction();if(d&&summaries.count(d->getName().str()))continue;
        for(auto &arg:c->args())if(arg->stripPointerCasts()==e.owner) {
         row["status"]="obligation";row["reason"]="owner escapes to an unknown effect between destroy and schedule";
        }
       }
     }
    }
   }
   rows.push_back(std::move(row));
  }
 }
 return rows;
}

// Fuse a proved resource loader/unpacker pair into its existing retained native
// getter. No new decoder, allocation policy, raw-byte view or runtime provider.
namespace {
bool closedOwner(Value *root,CallInst *unpack,StringRef release,unsigned &visited,
                 std::string &reason) {
 auto &m=*unpack->getModule();SmallVector<Value*> pending{root};SmallPtrSet<Value*,32> seen;
 std::set<std::pair<StructType*,unsigned>> fields;
 auto field=[](Value *address)->std::optional<std::pair<StructType*,unsigned>> {
  auto *g=dyn_cast<GetElementPtrInst>(address);if(!g||g->getNumIndices()!=2)return std::nullopt;
  auto *s=dyn_cast<StructType>(g->getSourceElementType());if(!s||s->isOpaque())return std::nullopt;
  auto idx=g->idx_begin();auto *zeroIndex=dyn_cast<ConstantInt>(idx->get());++idx;
  auto *member=dyn_cast<ConstantInt>(idx->get());
  if(!zeroIndex||!zeroIndex->isZero()||!member||member->getZExtValue()>=s->getNumElements())return std::nullopt;
  return std::make_pair(s,unsigned(member->getZExtValue()));
 };
 while(!pending.empty()) {
  auto *value=pending.pop_back_val();if(!seen.insert(value).second)continue;
  if(seen.size()>4096){reason="owner graph exceeds finite proof bound";return false;}
  for(auto *u:value->users()) {
   if(u==unpack)continue;
   if(auto *r=dyn_cast<ReturnInst>(u)) {
    auto *f=r->getFunction();
    if(!f->hasLocalLinkage()){reason="returned owner escapes the closed module";return false;}
    for(auto *fu:f->users()) {
     auto *call=dyn_cast<CallInst>(fu);
     if(!call||call->getCalledFunction()!=f){reason="returned owner crosses an indirect or address-taken boundary";return false;}
     pending.push_back(call);
    }
   }else if(auto *s=dyn_cast<StoreInst>(u)) {
    if(s->getValueOperand()!=value||s->isAtomic()||s->isVolatile()){reason="owner has a raw or volatile storage observer";return false;}
    auto key=field(s->getPointerOperand());if(!key){reason="owner escapes to unproved storage";return false;}
    // Typed field loads alone do not exclude raw observers of their enclosing
    // allocation. Until that graph is proved, admit only nonescaping local
    // aggregate storage. In particular, a callback context is not a proof.
    auto *storage=dyn_cast<AllocaInst>(getUnderlyingObject(s->getPointerOperand()));
    if(!storage){reason="owner stored in an enclosing allocation needs a complete raw-alias/callback ownership proof";return false;}
    SmallVector<Value*> addresses{storage};SmallPtrSet<Value*,32> aliases;
    while(!addresses.empty()) {
     auto *address=addresses.pop_back_val();if(!aliases.insert(address).second)continue;
     for(auto *alias:address->users()) {
      if(auto *g=dyn_cast<GetElementPtrInst>(alias)){addresses.push_back(g);continue;}
      if(auto *l=dyn_cast<LoadInst>(alias)) {if(!l->getType()->isAggregateType()&&!l->isAtomic()&&!l->isVolatile())continue;}
      if(auto *store=dyn_cast<StoreInst>(alias)) {if(store->getPointerOperand()==address&&!store->getValueOperand()->getType()->isAggregateType()&&!store->isAtomic()&&!store->isVolatile())continue;}
      reason="enclosing owner storage has an unproved raw observer";return false;
     }
    }
    if(fields.insert(*key).second)for(auto &f:m)for(auto &i:instructions(f))if(auto *g=dyn_cast<GetElementPtrInst>(&i))
     if(field(g)==key)for(auto *alias:g->users()) {
      if(auto *l=dyn_cast<LoadInst>(alias)) {
       if(l->isAtomic()||l->isVolatile()||!l->getType()->isPointerTy()){reason="owner slot has a fixed-width or volatile observer";return false;}
       pending.push_back(l);
      }else if(auto *store=dyn_cast<StoreInst>(alias)) {
       if(store->getPointerOperand()!=g||store->isAtomic()||store->isVolatile()||!store->getValueOperand()->getType()->isPointerTy()){reason="owner slot has an incompatible store";return false;}
      }else {reason="owner slot address escapes its typed storage graph";return false;}
     }
   }else if(auto *call=dyn_cast<CallInst>(u)) {
    auto *f=call->getCalledFunction();
    if(f&&f->getName()==release&&call->arg_size()==1&&call->getArgOperand(0)==value)continue;
    if(!f||f->isDeclaration()||!f->hasLocalLinkage()){reason="owner escapes to an unknown service or cross-module consumer";return false;}
    for(unsigned j=0;j<call->arg_size();++j)if(call->getArgOperand(j)==value) {
     if(j>=f->arg_size()){reason="owner escapes through varargs";return false;}
     pending.push_back(f->getArg(j));
    }
   }else if(auto *c=dyn_cast<ICmpInst>(u)) {
    if(!c->isEquality()||(!isa<ConstantPointerNull>(c->getOperand(0))&&!isa<ConstantPointerNull>(c->getOperand(1)))){reason="owner address identity is observed";return false;}
   }else if(isa<PHINode>(u)||isa<SelectInst>(u)||isa<BitCastInst>(u))pending.push_back(cast<Value>(u));
   else {reason="owner has a raw-byte or unproved alias observer";return false;}
  }
 }
 visited=seen.size();return true;
}
}
json::Array nativeResourceFusions(Module &m,const json::Array &contracts,bool apply) {
 json::Array rows;
 for(auto &f:m)if(!f.isDeclaration()) {
  DominatorTree dt(f);SmallVector<CallInst*> calls;std::map<Instruction*,unsigned> locators;
  unsigned ordinal=0;for(auto &i:instructions(f)){locators[&i]=++ordinal;if(auto *c=dyn_cast<CallInst>(&i))calls.push_back(c);}
  for(auto *raw:calls)for(auto &v:contracts) {
   auto &contract=*v.getAsObject();auto *unpacker=raw->getCalledFunction();
   if(!unpacker||unpacker->getName()!=*contract.getString("unpack"))continue;
   if(raw->arg_size())if(auto *load=dyn_cast<CallInst>(raw->getArgOperand(0)))
    if(load->getCalledFunction()&&load->getCalledFunction()->getName()!=*contract.getString("load"))continue;
   auto row=site(*raw,locators[raw],"R6");row["domain"]="serialized-resource-to-retained-native-view";
   row["status"]="blocked";
   auto prove=[&]()->std::string {
    if(raw->arg_size()!=2||!raw->getType()->isIntegerTy(32)||!raw->getArgOperand(1)->getType()->isPointerTy())return "unpack signature differs from typed service contract";
    auto *load=dyn_cast<CallInst>(raw->getArgOperand(0));
    if(!load||!load->getCalledFunction()||load->getCalledFunction()->getName()!=*contract.getString("load"))return "raw resource does not come directly from the contracted loader";
    if(load->arg_size()!=5||!load->getType()->isPointerTy()||load->getParent()!=raw->getParent())return "load/unpack ownership requires a straight-line pair";
    if(load->getCallingConv()!=CallingConv::C||raw->getCallingConv()!=CallingConv::C||load->isMustTailCall()||raw->isMustTailCall()||load->hasOperandBundles()||raw->hasOperandBundles())return "nonstandard calling convention or operand bundle";
    if(auto *required=contract.getArray("require_zero_arguments"))for(auto &v:*required) {
     auto index=v.getAsInteger();
     if(!index||*index<0||*index>=5||!zero(load->getArgOperand(*index)))return "allocation direction or compression policy differs from retained getter contract";
    }
    if(!dt.dominates(raw->getArgOperand(1),load))return "native-view output address is not available before allocation";
    for(auto *i=load->getNextNode();i&&i!=raw;i=i->getNextNode())
     if(i->mayHaveSideEffects()||i->mayReadFromMemory())return "intervening effects prevent loader/unpacker fusion";
    for(auto *u:load->users())if(u!=raw) {
     auto *i=dyn_cast<Instruction>(u);if(!i||!dt.dominates(raw,i))return "owner escapes before native-view construction";
    }
    unsigned graphValues=0;std::string ownerReason;
    if(!closedOwner(load,raw,*contract.getString("release"),graphValues,ownerReason))return ownerReason;
    SmallVector<Value*> args;SmallVector<Type*> types;
    auto *mapping=contract.getArray("arguments");if(!mapping)return "missing getter argument mapping";
    for(auto &a:*mapping) {
     Value *value=nullptr;
     if(auto index=a.getAsInteger()){if(*index<0||*index>=5)return "invalid getter argument index";value=load->getArgOperand(*index);}
     else if(a.getAsString()==StringRef("output"))value=raw->getArgOperand(1);
     if(!value||(!value->getType()->isIntegerTy(32)&&!value->getType()->isPointerTy()))return "getter argument lacks native service ABI proof";
     args.push_back(value);types.push_back(value->getType());
    }
    auto *signature=FunctionType::get(load->getType(),types,false);
    auto getterName=*contract.getString("get");
    if(auto *existing=m.getFunction(getterName))if(existing->getFunctionType()!=signature||existing->getCallingConv()!=CallingConv::C)return "getter declaration disagrees with native service ABI";
    row["loader"]=load->getCalledFunction()->getName().str();row["getter"]=getterName.str();
    row["status"]="transformed";row["allocation_direction"]="head";
    row["owner_graph_values"]=int64_t(graphValues);
    row["ownership"]="one retained allocation; unchanged caller release or returned ownership; native view borrows that owner";
    if(apply) {
     IRBuilder<> b(load);auto target=m.getOrInsertFunction(getterName,signature);
     auto *owner=b.CreateCall(target,args,"native.resource.owner");
     IRBuilder<> at(raw);auto *valid=at.CreateICmpNE(owner,ConstantPointerNull::get(cast<PointerType>(owner->getType())));
     raw->replaceAllUsesWith(at.CreateZExt(valid,raw->getType()));
     raw->eraseFromParent();load->replaceAllUsesWith(owner);load->eraseFromParent();
    }
    return "source-owned retained getter; matching allocation policy; no raw observer; complete output/owner lifetime and service ABI mapping";
   };
   row["reason"]=prove();rows.push_back(std::move(row));break;
  }
 }
 return rows;
}

json::Array nativeAllocationRules(Module &m,const json::Array &contracts) {
 json::Array rows;const auto &dl=m.getDataLayout();
 DataLayout arm("e-p:32:32-i64:64-v128:64:128-a:0:32-n32-S64");
 for(auto &f:m)if(!f.isDeclaration()) {
  unsigned ordinal=0;
  for(auto &i:instructions(f)) {
   ++ordinal;auto *call=dyn_cast<CallBase>(&i);if(!call||!call->getCalledFunction())continue;
   for(auto &v:contracts) {
    auto &contract=*v.getAsObject();if(call->getCalledFunction()->getName()!=*contract.getString("function"))continue;
    auto arg=contract.getInteger("size_argument");if(!arg||*arg<0||unsigned(*arg)>=call->arg_size())continue;
    auto row=site(i,ordinal,"R2");row["operation"]="allocation-extent";
    row["domain"]="native-allocation";row["status"]="obligation";
    row["requested_bytes"]=valueText(call->getArgOperand(*arg));
    auto *size=dyn_cast<ConstantInt>(call->getArgOperand(*arg));
    json::Array layouts;std::map<std::string,Type*> types;
    SmallVector<Value*> pending{call};SmallPtrSet<Value*,32> seen;
    while(!pending.empty()) {
     auto *value=pending.pop_back_val();if(!seen.insert(value).second)continue;
     for(auto *u:value->users()) {
      if(auto *g=dyn_cast<GetElementPtrInst>(u)) {
       if(g->getPointerOperand()==value)if(auto *s=dyn_cast<StructType>(g->getSourceElementType()))if(s->hasName())types[s->getName().str()]=s;
      }else if(isa<PHINode>(u)||isa<SelectInst>(u)||isa<BitCastInst>(u))pending.push_back(cast<Value>(u));
     }
    }
    bool candidate=false;
    for(auto &[name,t]:types) {
     std::map<uint64_t,Type*> ls;
     if(!leaves(t,dl,0,ls)||!llvm::any_of(ls,[](auto &v){return v.second->isPointerTy();}))continue;
     auto original=arm.getTypeAllocSize(t).getFixedValue(),native=dl.getTypeAllocSize(t).getFixedValue();
     auto alignment=dl.getABITypeAlign(t).value();
     json::Object layout{{"type",cast<StructType>(t)->getName().str()},
         {"original_bytes",int64_t(original)},{"native_bytes",int64_t(native)},
         {"native_alignment",int64_t(alignment)}};
     if(size&&size->getZExtValue()==original&&original<native) {
      candidate=true;layout["reason"]="original extent matches a widened native typed consumer; complete allocation/clear/copy/alias and peak-live-byte proofs are still required";
      if(alignment>uint64_t(contract.getInteger("minimum_alignment").value_or(1)))
       layout["alignment_obligation"]="allocator contract does not guarantee this native type alignment";
     }else layout["reason"]="typed consumer indexed; numeric size alone proves neither owner shape nor array count";
     layouts.push_back(std::move(layout));
    }
    row["layouts"]=std::move(layouts);
    row["reason"]=candidate?"representation-dependent allocation candidate; resizing rejected until the connected owner graph and allocator contract are proved":
      "allocation inventoried; source type/count, alignment, aliases, byte observers and simultaneous lifetimes remain proof obligations";
    if(candidate)row["status"]="blocked";
    rows.push_back(std::move(row));break;
   }
  }
 }
 return rows;
}

json::Array nativeCallRules(Module &m,const json::Object &signatures,const json::Array &globalFacts,bool apply) {
 json::Array rows;SmallVector<Function*> declarations;
 std::set<std::string> globals;for(auto &v:globalFacts)globals.insert(v.getAsString()->str());
 for(auto &f:m)if(f.isDeclaration())declarations.push_back(&f);
 std::map<Instruction*,unsigned> locators;
 for(auto &f:m){unsigned n=0;for(auto &i:instructions(f))locators[&i]=++n;}
 auto spelling=[](Type *t){std::string s;raw_string_ostream o(s);t->print(o);return s;};
 for(auto *old:declarations) {
  auto *sig=signatures.getObject(old->getName());if(!sig)continue;
  auto *types=sig->getArray("argument_types");if(!types||types->size()!=old->arg_size())continue;
  SmallVector<unsigned> changed;
  for(unsigned j=0;j<old->arg_size();++j)
   if((*types)[j].getAsString()==StringRef("ptr")&&!old->getArg(j)->getType()->isPointerTy())changed.push_back(j);
  if(changed.empty())continue;
  SmallVector<CallInst*> calls;bool closed=true;
  for(auto *u:old->users()) {
   auto *c=dyn_cast<CallInst>(u);
   if(!c||c->getCalledFunction()!=old)closed=false;else calls.push_back(c);
  }
  // LLVM use-list order is not a stable site ordering across bitcode/text.
  llvm::sort(calls,[&](auto *a,auto *b){
   if(a->getFunction()->getName()!=b->getFunction()->getName())return a->getFunction()->getName()<b->getFunction()->getName();
   return locators[a]<locators[b];
  });
  std::string reason;
  auto prove=[&]()->bool {
   if(!closed){reason="function address escapes the proved direct-call component";return false;}
   if(sig->getString("conflict")){reason="authoritative native provider signatures conflict";return false;}
   if(old->isVarArg()||sig->getBoolean("variadic").value_or(true)||old->getCallingConv()!=CallingConv::C||
      sig->getInteger("calling_convention")!=int64_t(CallingConv::C)){reason="variadic or non-C ABI is outside pointer transport admission";return false;}
   if(sig->getString("return_type")!=spelling(old->getReturnType())||
      (!old->getReturnType()->isVoidTy()&&!old->getReturnType()->isIntegerTy()&&!old->getReturnType()->isPointerTy())) {
    reason="return ABI needs an independent complete boundary proof";return false;
   }
   for(unsigned j=0;j<old->arg_size();++j) {
    if(llvm::is_contained(changed,j)) {
     if(!old->getArg(j)->getType()->isIntegerTy(32)&&!old->getArg(j)->getType()->isIntegerTy(64)){
      reason="pointer transport has an unsupported original argument width";return false;
     }
    }else if((*types)[j].getAsString()!=spelling(old->getArg(j)->getType())||
             (!old->getArg(j)->getType()->isIntegerTy()&&!old->getArg(j)->getType()->isPointerTy())) {
     reason="unrelated argument ABI differs or requires aggregate legalization";return false;
    }
   }
   auto supported=[](AttributeSet attrs) {
    for(auto a:attrs)if(!a.hasAttribute(Attribute::NoUndef)&&!a.hasAttribute(Attribute::SExt)&&!a.hasAttribute(Attribute::ZExt))return false;
    return true;
   };
   for(auto j:changed)if(!supported(old->getAttributes().getParamAttrs(j))){reason="parameter attributes need an independent ABI proof";return false;}
   for(auto *c:calls) {
    if(c->arg_size()!=old->arg_size()||c->getCallingConv()!=CallingConv::C||c->isMustTailCall()||c->hasOperandBundles()) {
     reason="call-site convention, arity, tail boundary or operand bundle is unproved";return false;
    }
    for(auto j:changed) {
     Transport t(&globals);auto *value=c->getArgOperand(j);
     if(!supported(c->getAttributes().getParamAttrs(j))||!t.visit(value)||(!t.root&&!zero(value))) {
      reason="not every direct caller supplies a proved native pointer or null";return false;
     }
    }
   }
   reason="complete native provider ABI agrees; all direct callers carry proved native addresses; no function-address escape";return true;
  };
  bool admitted=prove();
  for(auto *c:calls) {
   auto row=site(*c,locators[c],"R4");row["related_rule"]="R1";
   json::Array transports;bool narrowing=false;
   for(auto j:changed) {
    Transport t(&globals);auto *value=c->getArgOperand(j);bool native=t.visit(value)&&t.root;
    transports.push_back(json::Object{{"argument",int64_t(j)},
      {"source_bits",int64_t(value->getType()->isIntegerTy()?value->getType()->getIntegerBitWidth():0)},
      {"kind",zero(value)?"null":native?"native-address":"unknown"},
      {"narrowed",native&&t.narrow}});
    narrowing|=native&&t.narrow;
   }
   row["pointer_transports"]=std::move(transports);
   row["recovers_narrowed_address"]=admitted&&narrowing;
   row["provider_signature"]=json::Object(*sig);
   row["callee"]=old->getName().str();row["domain"]="native-pointer-call-transport";
   row["status"]=admitted?"transformed":"blocked";row["reason"]=reason;rows.push_back(std::move(row));
  }
  if(!admitted||!apply||calls.empty())continue;
  SmallVector<Type*> targetTypes;for(auto &a:old->args())targetTypes.push_back(a.getType());
  auto *ptr=PointerType::getUnqual(m.getContext());for(auto j:changed)targetTypes[j]=ptr;
  auto name=old->getName().str();old->setName(name+".native.old");
  auto *target=Function::Create(FunctionType::get(old->getReturnType(),targetTypes,false),old->getLinkage(),name,m);
  target->copyAttributesFrom(old);
  for(auto j:changed){target->removeParamAttr(j,Attribute::SExt);target->removeParamAttr(j,Attribute::ZExt);}
  for(auto *c:calls) {
   SmallVector<Value*> args;for(auto &a:c->args())args.push_back(a);
   std::map<Value*,Value*> values;for(auto j:changed)args[j]=recover(args[j],values);
   IRBuilder<> b(c);auto *nc=b.CreateCall(target,args);nc->setAttributes(c->getAttributes());
   nc->setCallingConv(c->getCallingConv());nc->setTailCallKind(c->getTailCallKind());nc->copyMetadata(*c);
   for(auto j:changed){nc->removeParamAttr(j,Attribute::SExt);nc->removeParamAttr(j,Attribute::ZExt);}
   c->replaceAllUsesWith(nc);c->eraseFromParent();
  }
  old->eraseFromParent();
 }
 return rows;
}
