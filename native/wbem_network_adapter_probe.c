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

int main(int argc, char **argv)
{
    IWbemLocator *locator;
    IWbemServices *services;
    IEnumWbemClassObject *rows;
    IWbemClassObject *row;
    ULONG bytes = 0, count;
    unsigned addresses = 0, missing = 0;
    IP_ADAPTER_ADDRESSES *adapters, *a;
    BSTR ns = SysAllocString(L"ROOT\\CIMV2"), wql = SysAllocString(L"WQL");
    BSTR query = SysAllocString(L"SELECT * FROM Win32_NetworkAdapterConfiguration WHERE IPEnabled=TRUE");
    BOOL expect_empty = argc == 2 && !strcmp(argv[1], "empty");

    REQUIRE(expect_empty || (argc == 2 && !strcmp(argv[1], "null")));
    REQUIRE(GetAdaptersAddresses(AF_UNSPEC, GAA_FLAG_INCLUDE_GATEWAYS, NULL, NULL, &bytes) == ERROR_BUFFER_OVERFLOW);
    adapters = malloc(bytes);
    REQUIRE(adapters && GetAdaptersAddresses(AF_UNSPEC, GAA_FLAG_INCLUDE_GATEWAYS, NULL, adapters, &bytes) == NO_ERROR);
    REQUIRE(SUCCEEDED(CoInitializeEx(NULL, COINIT_MULTITHREADED)));
    REQUIRE(CoCreateInstance(&CLSID_WbemLocator, NULL, CLSCTX_INPROC_SERVER, &IID_IWbemLocator, (void **)&locator) == S_OK);
    REQUIRE(IWbemLocator_ConnectServer(locator, ns, NULL, NULL, NULL, 0, NULL, NULL, &services) == S_OK);
    REQUIRE(IWbemServices_ExecQuery(services, wql, query, WBEM_FLAG_FORWARD_ONLY | WBEM_FLAG_RETURN_IMMEDIATELY, NULL, &rows) == S_OK);
    for (;;)
    {
        VARIANT mac, index, description;
        HRESULT hr = IEnumWbemClassObject_Next(rows, 5000, 1, &row, &count);
        if (hr == WBEM_S_FALSE && count == 0) break;
        REQUIRE(hr == S_OK && count == 1);
        REQUIRE(IWbemClassObject_Get(row, L"MACAddress", 0, &mac, NULL, NULL) == S_OK);
        REQUIRE(IWbemClassObject_Get(row, L"Description", 0, &description, NULL, NULL) == S_OK);
        REQUIRE(IWbemClassObject_Get(row, L"Index", 0, &index, NULL, NULL) == S_OK);
        REQUIRE(index.vt == VT_I4 && description.vt == VT_BSTR);
        for (a = adapters; a && a->IfIndex != (ULONG)index.lVal; a = a->Next) {}
        REQUIRE(a && a->IfType != IF_TYPE_SOFTWARE_LOOPBACK);
        if (a->PhysicalAddressLength == 6)
        {
            const BYTE *b = a->PhysicalAddress;
            WCHAR expected[18];
            swprintf(expected, 18, L"%02x:%02x:%02x:%02x:%02x:%02x", b[0], b[1], b[2], b[3], b[4], b[5]);
            REQUIRE(mac.vt == VT_BSTR && mac.bstrVal && !wcsicmp(expected, mac.bstrVal));
            addresses++;
        }
        else
        {
            if (expect_empty) REQUIRE(mac.vt == VT_BSTR && mac.bstrVal && !SysStringLen(mac.bstrVal));
            else REQUIRE(mac.vt == VT_NULL);
            missing++;
        }
        VariantClear(&mac);
        VariantClear(&description);
        VariantClear(&index);
        IWbemClassObject_Release(row);
    }
    printf("mode=%s real=%u missing=%u\n", argv[1], addresses, missing);
    REQUIRE(addresses && missing);
    IEnumWbemClassObject_Release(rows);
    IWbemServices_Release(services);
    IWbemLocator_Release(locator);
    CoUninitialize();
    SysFreeString(query);
    SysFreeString(wql);
    SysFreeString(ns);
    free(adapters);
    return 0;
}
