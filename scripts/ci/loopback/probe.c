/* Test only ephemeral IPv4 loopback sockets in this runner. */
#include <winsock2.h>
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

int main(int argc, char **argv)
{
    WSADATA data;
    struct sockaddr_in addr = {0};
    int len = sizeof(addr);
    setvbuf(stdout, NULL, _IONBF, 0);
    printf("bits %u\n", (unsigned)(8 * sizeof(void *)));
    if (argc != 2) return 3;
    if (WSAStartup(MAKEWORD(2, 2), &data)) return 4;
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    SOCKET sock = stream();
    if (!strcmp(argv[1], "listen")) {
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
