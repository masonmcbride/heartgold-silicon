// Bulk reads and fixed-size SHA encoding for declared asset inputs. MIT.
#pragma once
#include <CommonCrypto/CommonDigest.h>
#include <filesystem>
#include <fstream>
#include <string>
#include <stdexcept>

inline std::string assetRead(const std::filesystem::path &Path) {
  std::ifstream File(Path,std::ios::binary|std::ios::ate);
  if(!File)throw std::runtime_error("missing declared asset input: "+Path.string());
  auto Size=File.tellg();
  if(Size<0 || uintmax_t(Size)>std::string().max_size())throw std::runtime_error("invalid asset input extent: "+Path.string());
  std::string Bytes(size_t(Size),'\0');File.seekg(0);
  if(!Bytes.empty() && !File.read(Bytes.data(),std::streamsize(Bytes.size())))throw std::runtime_error("cannot read complete asset input: "+Path.string());
  return Bytes;
}
inline std::string assetSHA(const std::string &Bytes) {
  if(Bytes.size()>UINT32_MAX)throw std::runtime_error("asset input exceeds declared 32-bit file extent");
  unsigned char Digest[CC_SHA256_DIGEST_LENGTH];
  CC_SHA256(Bytes.data(),CC_LONG(Bytes.size()),Digest);
  constexpr char Hex[]="0123456789abcdef";std::string Result(64,'0');
  for(unsigned I=0;I<32;++I){Result[2*I]=Hex[Digest[I]>>4];Result[2*I+1]=Hex[Digest[I]&15];}
  return Result;
}
