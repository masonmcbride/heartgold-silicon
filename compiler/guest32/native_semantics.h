// Native rules are independent of the guest32 operation catalog.
#pragma once
#include "llvm/Support/JSON.h"
namespace llvm { class Module; }
// Analysis and application use the same prepared IR and deterministic locators.
// Application returns the same receipts; the caller checks them before publishing.
llvm::json::Array nativeSemanticRules(llvm::Module &, const llvm::json::Array &tables,
                                     const llvm::json::Array &globals, bool apply);
llvm::json::Array nativeResourceRules(llvm::Module &, const llvm::json::Array &effects);
llvm::json::Array nativeResourceFusions(llvm::Module &, const llvm::json::Array &contracts,
                                      bool apply);
llvm::json::Array nativeAllocationRules(llvm::Module &, const llvm::json::Array &contracts);
llvm::json::Array nativeCallRules(llvm::Module &, const llvm::json::Object &signatures,
                                 const llvm::json::Array &globals, bool apply);
