// Parallel content snapshots with per-file identity checks. SPDX-License-Identifier: MIT
#include <atomic>
#include <mutex>
#include <set>
#include <thread>
#include <sys/stat.h>

static J snapshotIdentity(const std::string &path) {
 struct stat s;if(stat(path.c_str(),&s))throw std::runtime_error("cannot stat proof input: "+path);
 if(!S_ISREG(s.st_mode))throw std::runtime_error("proof input is not a regular file: "+path);
 return J::array({uint64_t(s.st_dev),uint64_t(s.st_ino),int64_t(s.st_size),
   int64_t(s.st_mtimespec.tv_sec)*1000000000+s.st_mtimespec.tv_nsec,
   int64_t(s.st_ctimespec.tv_sec)*1000000000+s.st_ctimespec.tv_nsec});
}
static int fingerprintFiles(const char *input,const char *output) {
 uint64_t started=now();J request=J::parse(read(input));
 auto paths=request.at("files").get<std::vector<std::string>>();unsigned workers=request.value("workers",8u);
 if(!workers||workers>64)throw std::runtime_error("invalid fingerprint worker count");
 const J previous=request.value("previous",J::object());
 std::set<std::string> seen;
 auto destination=fs::absolute(output).lexically_normal();
 if(destination==fs::absolute(input).lexically_normal())throw std::runtime_error("proof report overwrites request");
 for(auto &path:paths)if(!seen.insert(path).second||destination==fs::absolute(path).lexically_normal())throw std::runtime_error("duplicate or overwritten proof input");
 std::vector<J> records(paths.size());std::atomic<size_t> next{0},reused{0};std::atomic<bool> failed{false};std::mutex lock;std::string error;
 std::vector<std::thread> threads;
 for(unsigned w=0;w<std::min<size_t>(workers,paths.size());++w)threads.emplace_back([&]{
  while(!failed){size_t i=next++;if(i>=paths.size())break;
   try{
    auto &path=paths[i];J before=snapshotIdentity(path);auto old=previous.find(path);
    if(old!=previous.end()&&old->is_object()&&old->value("identity",J())==before&&old->contains("sha256")&&(*old)["sha256"].is_string()){
      records[i]=*old;++reused;continue;
    }
    auto digest=hash(read(path));
    if(snapshotIdentity(path)!=before)throw std::runtime_error("input modified during proof snapshot: "+path);
    records[i]=J{{"identity",std::move(before)},{"sha256",std::move(digest)}};
   }catch(const std::exception &e){std::lock_guard<std::mutex> guard(lock);failed=true;error=e.what();return;}
  }
 });
 for(auto &thread:threads)thread.join();if(failed)throw std::runtime_error(error);
 J files=J::object();for(size_t i=0;i<paths.size();++i)files[paths[i]]=std::move(records[i]);
 write(output,J{{"files",std::move(files)},{"count",paths.size()},{"reused",size_t(reused)},
   {"seconds",double(now()-started)/1e9}}.dump()+"\n");return 0;
}
