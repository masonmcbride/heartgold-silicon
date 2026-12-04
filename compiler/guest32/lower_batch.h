// Finite declared job batch: private worker contexts, shared work within a worker.
// SPDX-License-Identifier: MIT
#include <atomic>
#include <filesystem>
#include <thread>

static int lowerBatch(const char *Request,const char *Report){
  auto Begin=std::chrono::steady_clock::now();
  auto Buffer=MemoryBuffer::getFile(Request);if(!Buffer)reject("lower batch request");
  StringRef Header=(*Buffer)->getBuffer(),Payload;
  bool Packed=Header.consume_front("HGABI1\n");
  if(Packed){
    size_t End=Header.find('\n');uint64_t Size=0;
    if(End==StringRef::npos || Header.take_front(End).getAsInteger(10,Size))reject("lower batch header length");
    Header=Header.drop_front(End+1);
    if(Size>Header.size())reject("truncated lower batch header");
    Payload=Header.drop_front(Size);Header=Header.take_front(Size);
  }
  auto Parsed=json::parse(Header);
  if(!Parsed){consumeError(Parsed.takeError());reject("lower batch JSON");}
  auto *Root=Parsed->getAsObject();if(!Root)reject("lower batch object");
  auto Workers=Root->getInteger("workers");
  auto *Rows=Root->getArray("jobs");
  if(!Workers || *Workers<1 || *Workers>64 || !Rows)reject("lower batch worker/job declaration");
  std::vector<std::vector<std::string>> Jobs;
  std::set<std::string> Inputs,Outputs;
  std::map<std::string,std::string> CanonicalPaths;
  auto Canonical=[&](const std::string &Path){
    auto Found=CanonicalPaths.find(Path);
    if(Found!=CanonicalPaths.end())return Found->second;
    return CanonicalPaths.emplace(Path,std::filesystem::weakly_canonical(Path).string()).first->second;
  };
  Inputs.insert(Canonical(Request));
  Outputs.insert(Canonical(Report));
  for(const auto &Row:*Rows){
    auto *Arguments=Row.getAsArray();
    if(!Arguments || Arguments->size()<3)reject("lower batch argument vector");
    std::vector<std::string> Args;
    for(const auto &Argument:*Arguments){
      auto Text=Argument.getAsString();if(!Text || Text->contains('\0'))reject("lower batch argument string");
      Args.push_back(Text->str());
    }
    if(Args[1].empty() || Args[1][0]=='-')reject("lower batch requires an IR input");
    Inputs.insert(Canonical(Args[1]));
    if(!Outputs.insert(Canonical(Args[2])).second)reject("duplicate lower batch output owner");
    for(size_t I=3;I<Args.size();++I){
      if(Args[I]=="--image" || Args[I]=="--native-ir" || Args[I]=="--abi"){
        if(++I==Args.size())reject("lower batch option value");
        Inputs.insert(Canonical(Args[I]));
      }else if(Args[I]=="--source-ir" || Args[I]=="--diagnose"){
        if(++I==Args.size())reject("lower batch option value");
        if(!Outputs.insert(Canonical(Args[I])).second)reject("duplicate lower batch output owner");
      }
    }
    Jobs.push_back(std::move(Args));
  }
  for(const auto &Path:Outputs)if(Inputs.count(Path))reject("lower batch output overwrites input");
  // Decode each distinct ABI once. Worker jobs share immutable native maps.
  // Standalone/legacy requests retain the file-based ABI interface.
  std::vector<ABI> ABIs;
  std::map<std::string,size_t> ABIPaths;
  if(Packed || Root->get("abi_lengths") || Root->get("abi_paths")){
    auto *Lengths=Root->getArray("abi_lengths");auto *Paths=Root->getObject("abi_paths");
    if(!Packed || !Lengths || !Paths)reject("lower batch ABI table");
    std::vector<StringRef> Buffers;
    for(const auto &Length:*Lengths){
      auto Size=Length.getAsInteger();
      if(!Size || *Size<0 || (uint64_t)*Size>Payload.size())reject("truncated lower batch ABI buffer");
      Buffers.push_back(Payload.take_front(*Size));Payload=Payload.drop_front(*Size);
    }
    if(!Payload.empty())reject("trailing lower batch ABI bytes");
    ABIs.resize(Buffers.size());
    std::atomic<size_t> NextABI{0};
    std::vector<std::thread> Decoders;
    for(unsigned I=0;I<std::min<size_t>(*Workers,Buffers.size());++I)
      Decoders.emplace_back([&]{
        while(true){
          size_t Index=NextABI.fetch_add(1);if(Index>=Buffers.size())break;
          auto Value=json::parse(Buffers[Index]);
          if(!Value){consumeError(Value.takeError());reject("lower batch ABI JSON");}
          auto *Object=Value->getAsObject();if(!Object)reject("lower batch ABI object");
          ABIs[Index].readObject(*Object);
        }
      });
    for(auto &Decoder:Decoders)Decoder.join();
    for(const auto &Path:*Paths){
      auto Index=Path.second.getAsInteger();
      if(!Index || *Index<0 || (uint64_t)*Index>=ABIs.size())reject("lower batch ABI index");
      ABIPaths.emplace(Path.first.str(),*Index);
    }
    for(const auto &Args:Jobs)for(size_t I=3;I<Args.size();++I)
      if(Args[I]=="--abi"){
        if(++I==Args.size() || !ABIPaths.count(Args[I]))reject("missing lower batch ABI buffer");
      }
  }
  if(auto EC=sys::fs::remove(Report))reject("cannot invalidate lower batch report: "+EC.message());
  struct Result { int Status=0;double Seconds=0;LowerTimes Times;std::string Log; };
  std::vector<Result> Results(Jobs.size());
  std::atomic<size_t> Next{0};std::atomic<bool> Failed{false};
  // One authoritative immutable catalog per declared path, shared by all jobs.
  // Dense job slots hold direct pointers; no worker rediscovers catalog identity.
  auto CatalogBegin=std::chrono::steady_clock::now();
  std::map<std::string,Image> Images;
  std::vector<const Image*> JobImages(Jobs.size(),nullptr);
  for(size_t J=0;J<Jobs.size();++J)for(size_t I=3;I<Jobs[J].size();++I)
    if(Jobs[J][I]=="--image"){
      const auto &Path=Jobs[J][++I];
      auto [Found,Inserted]=Images.try_emplace(CanonicalPaths.at(Path));
      if(Inserted)Found->second.read(Path);
      JobImages[J]=&Found->second;
    }
  double CatalogSeconds=std::chrono::duration<double>(std::chrono::steady_clock::now()-CatalogBegin).count();
  std::vector<std::thread> Threads;
  for(unsigned Worker=0;Worker<std::min<size_t>(*Workers,Jobs.size());++Worker)
    Threads.emplace_back([&]{
      LLVMContext Context;
      while(!Failed){
        size_t Index=Next.fetch_add(1);if(Index>=Jobs.size())break;
        auto &Args=Jobs[Index];std::vector<char*> Argv;
        for(auto &Arg:Args)Argv.push_back(Arg.data());
        auto Started=std::chrono::steady_clock::now();
        auto &R=Results[Index];
        raw_string_ostream Log(R.Log);
        const ABI *PreparedABI=nullptr;
        for(size_t I=3;I<Args.size();++I)if(Args[I]=="--abi"){
          auto Found=ABIPaths.find(Args[++I]);
          if(Found!=ABIPaths.end())PreparedABI=&ABIs[Found->second];
        }
        R.Status=lowerOne(Argv.size(),Argv.data(),&Context,JobImages[Index],&R.Times,&Log,PreparedABI);
        R.Seconds=std::chrono::duration<double>(std::chrono::steady_clock::now()-Started).count();
        if(R.Status)Failed=true;
      }
    });
  for(auto &Thread:Threads)Thread.join();
  if(Failed)return 1; // No successful batch report, hence no successful receipts.
  json::Array Records;
  for(size_t I=0;I<Jobs.size();++I){auto &R=Results[I];
    Records.push_back(json::Object{{"output",Jobs[I][2]},{"seconds",R.Seconds},{"stdout",R.Log},
      {"parse_seconds",R.Times.parse},{"catalog_seconds",R.Times.catalog},
      {"transform_seconds",R.Times.transform},{"output_seconds",R.Times.output}});
  }
  double Seconds=std::chrono::duration<double>(std::chrono::steady_clock::now()-Begin).count();
  std::error_code EC;raw_fd_ostream OS(Report,EC);if(EC)reject("lower batch report");
  OS<<formatv("{0:2}",json::Value(json::Object{{"jobs",std::move(Records)},
     {"catalog_loads",(int64_t)Images.size()},{"catalog_prepare_seconds",CatalogSeconds},{"abi_loads",(int64_t)ABIs.size()},
     {"abi_paths",(int64_t)ABIPaths.size()},{"seconds",Seconds}}))<<'\n';
  OS.close();return OS.has_error()?1:0;
}
