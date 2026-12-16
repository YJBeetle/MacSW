#ifdef _WIN32
#define _WIN32_WINNT 0x0601
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <windns.h>
#else
#include <arpa/inet.h>
#include <netdb.h>
#include <unistd.h>
#include <time.h>
#endif
#include <stdio.h>
#include <string.h>
static double ms(void) {
#ifdef _WIN32
    LARGE_INTEGER f,t;
    QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&t);
    return 1000.0*t.QuadPart/f.QuadPart;
#else
    return clock_gettime_nsec_np(CLOCK_MONOTONIC)/1e6;
#endif
}
static void query(const char *key,const char *name,int family,int flags){
    struct addrinfo h={0},*a=NULL,*p;
    h.ai_family=family;h.ai_flags=flags;h.ai_socktype=SOCK_STREAM;
    double t=ms();
    int rc=getaddrinfo(name,NULL,&h,&a);
    printf("Q\t%s\t%.3f\t%d\n",key,ms()-t,rc);
    if(!rc){
        for(p=a;p;p=p->ai_next){
            char buf[128]={0};unsigned scope=0;
            if(p->ai_family==AF_INET)inet_ntop(AF_INET,&((struct sockaddr_in*)p->ai_addr)->sin_addr,buf,sizeof(buf));
            else if(p->ai_family==AF_INET6){
                struct sockaddr_in6 *v=(struct sockaddr_in6*)p->ai_addr;
                inet_ntop(AF_INET6,&v->sin6_addr,buf,sizeof(buf));scope=v->sin6_scope_id;
            }else continue;
            printf("A\t%s\t%u\t%d\t%d\t%d\t%s\n",buf,scope,p->ai_flags,p->ai_socktype,p->ai_protocol,p->ai_canonname?p->ai_canonname:"-");
        }
        freeaddrinfo(a);
    }
    fflush(stdout);
}
int main(void){
    char host[256]={0},shortname[256]={0},*dot;
#ifdef _WIN32
    WSADATA w;
    if(WSAStartup(MAKEWORD(2,2),&w))return 2;
#endif
    if(gethostname(host,sizeof(host)))return 3;
    strcpy(shortname,host);dot=strchr(shortname,'.');if(dot)*dot=0;
    printf("H\t%s\n",host);
#ifdef _WIN32
    {
        double start = ms();
        DNS_RECORDA *record = NULL;
        DNS_STATUS rc = DnsQuery_A(host, DNS_TYPE_AAAA, DNS_QUERY_STANDARD, NULL, &record, NULL);
        printf("D\t%.3f\t%lu\n", ms() - start, (unsigned long)rc);
        if (record) DnsRecordListFree((DNS_RECORD *)record, DnsFreeRecordList);
    }
#endif
    query("literal","127.0.0.1",AF_INET,AI_NUMERICHOST);
    query("localhost","localhost",AF_UNSPEC,0);
    query("self",host,AF_UNSPEC,0);
    query("canon4",host,AF_INET,AI_CANONNAME);
    query("short",shortname,AF_INET,0);
    query("ipv6",host,AF_INET6,0);
    query("ipv4",host,AF_INET,0);
    query("repeat",host,AF_UNSPEC,0);
    query("v6literal","::1",AF_INET6,AI_NUMERICHOST);
#ifdef _WIN32
    WSACleanup();
#endif
    return 0;
}
