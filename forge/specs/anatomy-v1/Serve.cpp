// Local read-only native C++20 document server. Explicit route allowlist only.
#include <arpa/inet.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>
#include <signal.h>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <vector>
static bool sendAll(int fd,const std::string& s){size_t n=0;while(n<s.size()){auto r=send(fd,s.data()+n,s.size()-n,0);if(r<=0)return false;n+=size_t(r);}return true;}
int main(int argc,char** argv){try{
 if(argc<2||argc>4)throw std::runtime_error("Serve DOCUMENT_ROOT [PORT] [--daemon]");
 auto root=std::filesystem::canonical(argv[1]);int port=argc>=3?std::stoi(argv[2]):8827;if(port<1024||port>65535)throw std::runtime_error("invalid port");bool daemon=argc==4&&std::string(argv[3])=="--daemon";if(argc==4&&!daemon)throw std::runtime_error("invalid mode");
 int server=socket(AF_INET,SOCK_STREAM,0);if(server<0)throw std::runtime_error("socket failed");int yes=1;setsockopt(server,SOL_SOCKET,SO_REUSEADDR,&yes,sizeof(yes));sockaddr_in addr{};addr.sin_family=AF_INET;addr.sin_port=htons(port);inet_pton(AF_INET,"127.0.0.1",&addr.sin_addr);if(bind(server,(sockaddr*)&addr,sizeof(addr))<0||listen(server,16)<0)throw std::runtime_error("localhost port unavailable");
 if(daemon){pid_t pid=fork();if(pid<0)throw std::runtime_error("fork failed");if(pid>0){close(server);std::cout<<"http://127.0.0.1:"<<port<<"/ (pid "<<pid<<")\n";return 0;}setsid();int log=open((root/".server.log").c_str(),O_WRONLY|O_CREAT|O_APPEND,0600);if(log>=0){dup2(log,STDOUT_FILENO);dup2(log,STDERR_FILENO);close(log);}int null=open("/dev/null",O_RDONLY);if(null>=0){dup2(null,STDIN_FILENO);close(null);}}
 std::ofstream(root/".server.pid")<<getpid()<<'\n';signal(SIGPIPE,SIG_IGN);
 std::map<std::string,std::string> routes={{"/","index.html"},{"/index.html","index.html"},{"/spec","SPEC.txt"},{"/SPEC.txt","SPEC.txt"},{"/gemini","GEMINI_TASK.txt"},{"/GEMINI_TASK.txt","GEMINI_TASK.txt"},{"/registry.fana","registry.fana"},{"/registry.tsv","registry.tsv"},{"/references.tsv","references.tsv"},{"/FAMILIES.tsv","FAMILIES.tsv"},{"/registry-counts.txt","registry-counts.txt"},{"/assets/whole-body-atlas.png","assets/whole-body-atlas.png"},{"/assets/head-atlas.png","assets/head-atlas.png"},{"/handoff.zip","handoff.zip"},{"/prompt.txt","prompt.txt"},{"/generation.txt","generation.txt"}};
 for(auto id:{"front","side","three-quarter","under-chin","eyes","nose-lips","mouth-jaw","ear","back"}){std::string path="assets/reference/"+std::string(id)+".png";routes["/"+path]=path;}
 for(;;){int client=accept(server,nullptr,nullptr);if(client<0)continue;timeval timeout{5,0};setsockopt(client,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof(timeout));std::string request;char buffer[4096];while(request.find("\r\n\r\n")==std::string::npos&&request.size()<8192){auto n=recv(client,buffer,sizeof(buffer),0);if(n<=0)break;request.append(buffer,size_t(n));}std::istringstream line(request);std::string method,path,version;line>>method>>path>>version;path=path.substr(0,path.find('?'));
  auto route=routes.find(path);std::string body,status="200 OK",type="text/plain; charset=utf-8";
  if(method!="GET"){status="405 Method Not Allowed";body="GET only\n";}
  else if(route==routes.end()){status="404 Not Found";body="Unknown document route\n";}
  else {std::ifstream file(root/route->second,std::ios::binary);if(!file){status="404 Not Found";body="Document not found\n";}else{std::ostringstream bytes;bytes<<file.rdbuf();body=bytes.str();auto ext=std::filesystem::path(route->second).extension();if(ext==".zip")type="application/zip";else if(ext==".png")type="image/png";else if(ext==".html")type="text/html; charset=utf-8";}}
  std::string header="HTTP/1.1 "+status+"\r\nContent-Type: "+type+"\r\nContent-Length: "+std::to_string(body.size())+"\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n";if(sendAll(client,header))sendAll(client,body);close(client);
 }
 }catch(std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}
