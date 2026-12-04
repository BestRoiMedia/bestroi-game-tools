#pragma once
#include <cerrno>
#include <fcntl.h>
#include <filesystem>
#include <stdexcept>
#include <sys/file.h>
#include <unistd.h>

namespace forge {
class DirectoryLock {
  public:
    explicit DirectoryLock(const std::filesystem::path& directory)
        : descriptor(open(directory.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC)) {
        if (descriptor < 0)
            throw std::runtime_error("cannot open output directory " + directory.string());
        while (flock(descriptor, LOCK_EX) != 0) {
            if (errno == EINTR) continue;
            close(descriptor);
            throw std::runtime_error("cannot lock output directory " + directory.string());
        }
    }
    ~DirectoryLock() { close(descriptor); }
    DirectoryLock(const DirectoryLock&) = delete;
    DirectoryLock& operator=(const DirectoryLock&) = delete;
  private:
    int descriptor;
};
} // namespace forge
