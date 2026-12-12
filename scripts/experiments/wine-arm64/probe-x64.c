#include <stdio.h>
#include <windows.h>

#ifndef __x86_64__
#error Build this probe for Windows x86-64.
#endif

int main(void)
{
    SYSTEM_INFO info = {0};
    GetSystemInfo(&info);
    printf("Reported architecture: %u\n", info.wProcessorArchitecture);
    puts("MacSW Windows x64 probe passed");
    return 0;
}
