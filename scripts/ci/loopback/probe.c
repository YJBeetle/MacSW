/* Only connect to loopback. A fixed loopback port is used only on the isolated CI runner. */
#include <winsock2.h>
#include <ws2tcpip.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void check(int ok, const char *stage)
{
    if (!ok) {
        printf("failed %s %d\n", stage, WSAGetLastError());
        exit(1);
    }
}

static SOCKET stream(void)
{
    SOCKET sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    check(sock != INVALID_SOCKET, "socket");
    return sock;
}

static SOCKET accept_one(SOCKET listener)
{
    fd_set reads;
    struct timeval timeout = {15, 0};
    FD_ZERO(&reads);
    FD_SET(listener, &reads);
    int ready = select(0, &reads, NULL, NULL, &timeout);
    if (!ready) {
        puts("accept-timeout");
        exit(2);
    }
    check(ready == 1, "select");
    SOCKET peer = accept(listener, NULL, NULL);
    check(peer != INVALID_SOCKET, "accept");
    return peer;
}

static void mark(const char *name)
{
    printf("time %s %llu\n", name, (unsigned long long)GetTickCount64());
}

/* One AF_INET6 socket must actually accept both mapped v4 and native v6. */
static void dual_listener(int only)
{
    struct sockaddr_in6 addr = {0};
    int len = sizeof(addr);
    DWORD value = only;
    int size = sizeof(value);
    SOCKET sock = socket(AF_INET6, SOCK_STREAM, IPPROTO_TCP);
    check(sock != INVALID_SOCKET, "ipv6-socket");
    check(!setsockopt(sock, IPPROTO_IPV6, IPV6_V6ONLY, (const char *)&value, size), "set-v6only");
    check(!getsockopt(sock, IPPROTO_IPV6, IPV6_V6ONLY, (char *)&value, &size), "get-v6only");
    printf("v6only %lu\n", (unsigned long)value);
    addr.sin6_family = AF_INET6;
    check(!bind(sock, (struct sockaddr *)&addr, len), "bind");
    mark("bind");
    check(!listen(sock, 4), "listen");
    mark("listen");
    check(!getsockname(sock, (struct sockaddr *)&addr, &len), "getsockname");
    printf("ready %u\n", (unsigned)ntohs(addr.sin6_port));
    for (int i = 0; i < (only ? 1 : 2); ++i) {
        SOCKET peer = accept_one(sock);
        len = sizeof(addr);
        check(!getpeername(peer, (struct sockaddr *)&addr, &len), "peer");
        closesocket(peer);
        static const unsigned char mapped[] = {0,0,0,0,0,0,0,0,0,0,255,255,127,0,0,1};
        if (!memcmp(&addr.sin6_addr, mapped, sizeof(mapped))) mark("accepted-v4");
        else if (IN6_IS_ADDR_LOOPBACK(&addr.sin6_addr)) mark("accepted-v6");
        else exit(6);
    }
    closesocket(sock);
}

/* Exercise a short-lived launcher. Observe the child independently of its exit. */
static int spawn_child(void)
{
    char cmd[] = "probe.exe dual";
    char path[MAX_PATH];
    STARTUPINFOA si = {0};
    PROCESS_INFORMATION pi = {0};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    if (!GetModuleFileNameA(NULL, path, MAX_PATH)) return 7;
    mark("spawn");
    if (!CreateProcessA(path, cmd, NULL, NULL, TRUE, 0, NULL, NULL, &si, &pi)) {
        printf("failed spawn %lu\n", (unsigned long)GetLastError());
        return 8;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}

int main(int argc, char **argv)
{
    WSADATA data;
    struct sockaddr_in addr = {0};
    int len = sizeof(addr);
    setvbuf(stdout, NULL, _IONBF, 0);
    printf("bits %u\n", (unsigned)(8 * sizeof(void *)));
    if (argc != 2) return 3;
    if (!strcmp(argv[1], "parent")) return spawn_child();
    mark("entry");
    if (WSAStartup(MAKEWORD(2, 2), &data)) return 4;
    mark("winsock");
    if (!strcmp(argv[1], "dual") || !strcmp(argv[1], "only")) {
        dual_listener(!strcmp(argv[1], "only"));
        WSACleanup();
        puts("done");
        return 0;
    }
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    SOCKET sock = stream();
    if (!strcmp(argv[1], "listen") || !strcmp(argv[1], "rebind")) {
        if (!strcmp(argv[1], "rebind")) addr.sin_port = htons(25734);
        check(!bind(sock, (struct sockaddr *)&addr, len), "bind");
        check(!listen(sock, 2), "listen");
        check(!getsockname(sock, (struct sockaddr *)&addr, &len), "getsockname");
        /* First connect inside Wine, then leave the same socket open for macOS. */
        SOCKET client = stream();
        check(!connect(client, (struct sockaddr *)&addr, len), "self-connect");
        SOCKET peer = accept_one(sock);
        closesocket(peer);
        closesocket(client);
        printf("listening %u\n", (unsigned)ntohs(addr.sin_port));
        peer = accept_one(sock);
        closesocket(peer);
        puts("accepted");
    } else {
        int port = atoi(argv[1]);
        if (port < 1 || port > 65535) return 5;
        addr.sin_port = htons((unsigned short)port);
        check(!connect(sock, (struct sockaddr *)&addr, len), "host-connect");
        check(send(sock, "macsw", 5, 0) == 5, "send");
        puts("sent");
    }
    closesocket(sock);
    WSACleanup();
    return 0;
}
