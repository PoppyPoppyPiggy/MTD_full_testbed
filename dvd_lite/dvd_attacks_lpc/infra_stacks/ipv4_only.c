/* mavlink-routerd opens its TCP server as an IPv6 socket that also takes IPv4.  A kernel without IPv6 (some cloud
 * hosts) refuses that and the router then runs without a TCP server.  Preloaded into the router only, this gives it the
 * same server on IPv4.  gcc -shared -fPIC -O2 -o ipv4_only.so ipv4_only.c -ldl */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <netinet/in.h>
#include <string.h>
#include <sys/socket.h>

int socket(int domain, int type, int protocol) {
    int (*real)(int, int, int) = dlsym(RTLD_NEXT, "socket");
    return real(domain == AF_INET6 ? AF_INET : domain, type, protocol);
}

int bind(int fd, const struct sockaddr *addr, socklen_t len) {
    int (*real)(int, const struct sockaddr *, socklen_t) = dlsym(RTLD_NEXT, "bind");
    if (addr->sa_family == AF_INET6) {
        struct sockaddr_in v4;
        memset(&v4, 0, sizeof v4);
        v4.sin_family = AF_INET;
        v4.sin_port = ((const struct sockaddr_in6 *)addr)->sin6_port;
        v4.sin_addr.s_addr = htonl(INADDR_ANY);
        return real(fd, (struct sockaddr *)&v4, sizeof v4);
    }
    return real(fd, addr, len);
}
