/* The client and its real spawned helper see the same synthetic host. */
#include <assert.h>
#include <errno.h>
#include <netdb.h>
#include <netinet/in.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define HOST "fixture.local"

static int fake_hostname(char *buf, size_t len)
{
    return strlcpy(buf, HOST, len) >= len;
}

static int fake_lookup(const char *host, const char *service, const struct addrinfo *hints,
                       struct addrinfo **list)
{
#ifdef MACSW_RESOLVER_MAIN
    static struct addrinfo info[1024];
    static struct sockaddr_in6 addr[1024];
    int i, count = atoi(service);
    assert(!strcmp(host, HOST) && hints && hints->ai_family == AF_INET6);
    if (count == 2000) { errno = EACCES; return EAI_SYSTEM; }
    if (count == 2001) raise(SIGALRM);
    if (count == 2002) { alarm(0); sleep(30); }
    assert(count > 0 && count <= 1024);
    for (i = 0; i < count; ++i)
    {
        addr[i].sin6_len = sizeof(addr[i]);
        addr[i].sin6_family = AF_INET6;
        addr[i].sin6_scope_id = i + 1;
        info[i].ai_addr = (struct sockaddr *)&addr[i];
        info[i].ai_addrlen = sizeof(addr[i]);
        info[i].ai_socktype = SOCK_STREAM;
        info[i].ai_protocol = IPPROTO_TCP;
        if (i) info[i-1].ai_next = &info[i];
    }
    info[0].ai_canonname = HOST;
    *list = info;
    return 0;
#else
    /* Only excluded inputs may reach the Wine process's resolver. */
    (void)list;
    assert(strcmp(host, HOST) || (hints && (hints->ai_flags & AI_NUMERICHOST)) || !strcmp(service, "https"));
    return EAI_NONAME;
#endif
}

/* CI also exercises this single-threaded fixture on macOS 26, where pipe2
 * is not yet available. The actual FEX runtime always builds with SDK 27+. */
#if __ENVIRONMENT_MAC_OS_X_VERSION_MIN_REQUIRED__ < 270000
#define pipe2(fd, flags) pipe(fd)
#endif
#define gethostname fake_hostname
#define getaddrinfo fake_lookup
#define freeaddrinfo(list) ((void)(list))
#include "wine/macsw_local.h"

#ifndef MACSW_RESOLVER_MAIN
int main(int argc, char **argv)
{
    struct addrinfo hints = {.ai_family = AF_INET6}, *result = NULL, *ai;
    void *storage = NULL;
    unsigned int i = 0;
    assert(argc == 2);
    assert(local_lookup("other.local", "80", &hints, &result, &storage) == EAI_NONAME);
    assert(local_lookup(HOST, "https", &hints, &result, &storage) == EAI_NONAME);
    hints.ai_flags = AI_NUMERICHOST;
    assert(local_lookup(HOST, "80", &hints, &result, &storage) == EAI_NONAME);
    hints.ai_flags = 0;
    if (!strcmp(argv[1], "error"))
    {
        assert(local_lookup(HOST, "2000", &hints, &result, &storage) == EAI_SYSTEM);
        assert(errno == EACCES);
    }
    else if (!strcmp(argv[1], "alarm") || !strcmp(argv[1], "stalled"))
    {
        const char *service = !strcmp(argv[1], "alarm") ? "2001" : "2002";
        assert(local_lookup(HOST, service, &hints, &result, &storage) == EAI_AGAIN);
    }
    else
    {
        assert(!local_lookup(HOST, argv[1], &hints, &result, &storage));
        assert(result && !strcmp(result->ai_canonname, HOST));
        for (ai = result; ai; ai = ai->ai_next)
        {
            assert(ai->ai_socktype == SOCK_STREAM && ai->ai_protocol == IPPROTO_TCP);
            assert(ai->ai_family == AF_INET6 && ai->ai_addrlen == sizeof(struct sockaddr_in6));
            assert(((struct sockaddr_in6 *)ai->ai_addr)->sin6_scope_id == ++i);
        }
        assert(i == (unsigned int)atoi(argv[1]));
        free(storage);
        return 0;
    }
    assert(!result && !storage);
    assert(waitpid(-1, NULL, WNOHANG) == -1 && errno == ECHILD);
    return 0;
}
#endif
