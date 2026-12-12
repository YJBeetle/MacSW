/* Build as a normal test executable. Also run a test copy named SLDWORKS.exe
 * in a private test directory to check the Wine application-specific path.
 * Never print adapter names or addresses. */
#define COBJMACROS
#include <winsock2.h>
#include <windows.h>
#include <iphlpapi.h>
#include <wbemcli.h>
#include <stdio.h>

#define REQUIRE(expr) do { if (!(expr)) { fprintf(stderr, "failed at line %d: %s\n", __LINE__, #expr); return 1; } } while (0)

enum filter { ALL_IP_STATES, IP_ON, IP_OFF };

static BOOL ip_enabled(const IP_ADAPTER_ADDRESSES *a)
{
    return !!(a->Flags & (IP_ADAPTER_IPV4_ENABLED | IP_ADAPTER_IPV6_ENABLED));
}

static BOOL matches(const IP_ADAPTER_ADDRESSES *a, enum filter filter)
{
    return a->IfType != IF_TYPE_SOFTWARE_LOOPBACK &&
           (filter == ALL_IP_STATES || ip_enabled(a) == (filter == IP_ON));
}

/* Wine enumerates in GetAdaptersAddresses order. Check the entire result,
 * including missing, duplicated and unexpectedly filtered interfaces. */
static int check_query(IWbemServices *services, IP_ADAPTER_ADDRESSES *a, BOOL expect_empty,
                       enum filter filter, const WCHAR *statement)
{
    IEnumWbemClassObject *rows;
    IWbemClassObject *row;
    ULONG count;
    BSTR wql = SysAllocString(L"WQL"), query = SysAllocString(statement);

    REQUIRE(wql && query);
    REQUIRE(IWbemServices_ExecQuery(services, wql, query, WBEM_FLAG_FORWARD_ONLY | WBEM_FLAG_RETURN_IMMEDIATELY, NULL, &rows) == S_OK);
    for (;;)
    {
        VARIANT mac, index, description, ip;
        HRESULT hr = IEnumWbemClassObject_Next(rows, 5000, 1, &row, &count);
        if (hr == WBEM_S_FALSE && count == 0) break;
        REQUIRE(hr == S_OK && count == 1);
        REQUIRE(IWbemClassObject_Get(row, L"MACAddress", 0, &mac, NULL, NULL) == S_OK);
        REQUIRE(IWbemClassObject_Get(row, L"Description", 0, &description, NULL, NULL) == S_OK);
        REQUIRE(IWbemClassObject_Get(row, L"Index", 0, &index, NULL, NULL) == S_OK);
        REQUIRE(index.vt == VT_I4 && description.vt == VT_BSTR);
        REQUIRE(IWbemClassObject_Get(row, L"IPEnabled", 0, &ip, NULL, NULL) == S_OK);
        REQUIRE(ip.vt == VT_BOOL);
        while (a && !matches(a, filter)) a = a->Next;
        REQUIRE(a && a->IfIndex == (ULONG)index.lVal);
        REQUIRE(ip.boolVal == (ip_enabled(a) ? VARIANT_TRUE : VARIANT_FALSE));
        if (a->PhysicalAddressLength == 6)
        {
            const BYTE *b = a->PhysicalAddress;
            WCHAR expected[18];
            swprintf(expected, 18, L"%02x:%02x:%02x:%02x:%02x:%02x", b[0], b[1], b[2], b[3], b[4], b[5]);
            REQUIRE(mac.vt == VT_BSTR && mac.bstrVal && !wcsicmp(expected, mac.bstrVal));
        }
        else
        {
            if (expect_empty) REQUIRE(mac.vt == VT_BSTR && mac.bstrVal && !SysStringLen(mac.bstrVal));
            else REQUIRE(mac.vt == VT_NULL);
        }
        a = a->Next;
        VariantClear(&ip);
        VariantClear(&mac);
        VariantClear(&description);
        VariantClear(&index);
        IWbemClassObject_Release(row);
    }
    while (a && !matches(a, filter)) a = a->Next;
    REQUIRE(!a);
    IEnumWbemClassObject_Release(rows);
    SysFreeString(query);
    SysFreeString(wql);
    return 0;
}

int main(int argc, char **argv)
{
    IWbemLocator *locator;
    IWbemServices *services;
    ULONG bytes = 0;
    unsigned addresses = 0, missing = 0, enabled = 0, disabled = 0, v6_only = 0, no_mac_enabled = 0;
    IP_ADAPTER_ADDRESSES *adapters, *a;
    BSTR ns = SysAllocString(L"ROOT\\CIMV2");
    BOOL expect_empty = argc == 2 && !strcmp(argv[1], "empty");

    REQUIRE(expect_empty || (argc == 2 && !strcmp(argv[1], "null")));
    REQUIRE(GetAdaptersAddresses(AF_UNSPEC, GAA_FLAG_INCLUDE_GATEWAYS, NULL, NULL, &bytes) == ERROR_BUFFER_OVERFLOW);
    adapters = malloc(bytes);
    REQUIRE(adapters && GetAdaptersAddresses(AF_UNSPEC, GAA_FLAG_INCLUDE_GATEWAYS, NULL, adapters, &bytes) == NO_ERROR);
    for (a = adapters; a; a = a->Next)
    {
        if (a->IfType == IF_TYPE_SOFTWARE_LOOPBACK) continue;
        if (a->PhysicalAddressLength == 6) addresses++;
        else missing++;
        if (ip_enabled(a))
        {
            enabled++;
            if (a->PhysicalAddressLength != 6) no_mac_enabled++;
            if (!(a->Flags & IP_ADAPTER_IPV4_ENABLED)) v6_only++;
        }
        else disabled++;
    }
    REQUIRE(SUCCEEDED(CoInitializeEx(NULL, COINIT_MULTITHREADED)));
    REQUIRE(CoCreateInstance(&CLSID_WbemLocator, NULL, CLSCTX_INPROC_SERVER, &IID_IWbemLocator, (void **)&locator) == S_OK);
    REQUIRE(IWbemLocator_ConnectServer(locator, ns, NULL, NULL, NULL, 0, NULL, NULL, &services) == S_OK);
    REQUIRE(!check_query(services, adapters, expect_empty, ALL_IP_STATES,
                         L"SELECT * FROM Win32_NetworkAdapterConfiguration"));
    REQUIRE(!check_query(services, adapters, expect_empty, IP_ON,
                         L"SELECT * FROM Win32_NetworkAdapterConfiguration WHERE IPEnabled=TRUE"));
    REQUIRE(!check_query(services, adapters, expect_empty, IP_OFF,
                         L"SELECT * FROM Win32_NetworkAdapterConfiguration WHERE IPEnabled=FALSE"));
    printf("mode=%s real=%u missing=%u enabled=%u disabled=%u ipv6_only=%u enabled_without_mac=%u\n",
           argv[1], addresses, missing, enabled, disabled, v6_only, no_mac_enabled);
    REQUIRE(addresses && missing && enabled && disabled);
    IWbemServices_Release(services);
    IWbemLocator_Release(locator);
    CoUninitialize();
    SysFreeString(ns);
    free(adapters);
    return 0;
}
