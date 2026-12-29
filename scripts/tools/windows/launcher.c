/* Standalone Windows edition. The Python and Flet directories travel with the EXE. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <strsafe.h>

#define CAP 32768
static wchar_t root[CAP], program[CAP], python[CAP], client[CAP], command[CAP];

static int failed(void) {
    MessageBoxW(NULL, L"Could not start Fuwamado. Extract the entire ZIP to a local folder and try again.",
                L"Fuwamado", MB_OK | MB_ICONERROR);
    return 1;
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, LPWSTR args, int show) {
    DWORD length = GetModuleFileNameW(NULL, root, CAP);
    if (!length || length >= CAP) return failed();
    wchar_t *slash = wcsrchr(root, L'\\');
    if (!slash) return failed();
    *slash = 0;
    if (FAILED(StringCchPrintfW(program, CAP, L"%ls\\program", root)) ||
        FAILED(StringCchPrintfW(python, CAP, L"%ls\\python\\python.exe", root)) ||
        FAILED(StringCchPrintfW(client, CAP, L"%ls\\flet\\flet.exe", root)) ||
        GetFileAttributesW(client) == INVALID_FILE_ATTRIBUTES ||
        FAILED(StringCchPrintfW(command, CAP, L"\"%ls\" -B -X utf8 \"%ls\\main.py\" %ls", python, program, args))) {
        return failed();
    }
    *wcsrchr(client, L'\\') = 0;
    SetEnvironmentVariableW(L"FLET_PLATFORM", NULL);
    SetEnvironmentVariableW(L"FLET_FORCE_WEB_SERVER", NULL);
    SetEnvironmentVariableW(L"FLET_DISPLAY_URL_PREFIX", NULL);
    if (!SetEnvironmentVariableW(L"FLET_VIEW_PATH", client) ||
        !SetEnvironmentVariableW(L"FLET_SERVER_IP", L"127.0.0.1") ||
        !SetEnvironmentVariableW(L"FLET_SERVER_PORT", L"0")) return failed();

    STARTUPINFOW startup = {0};
    PROCESS_INFORMATION process;
    startup.cb = sizeof(startup);
    if (!CreateProcessW(python, command, NULL, NULL, FALSE, CREATE_NO_WINDOW,
                        NULL, program, &startup, &process)) return failed();
    CloseHandle(process.hThread);
    DWORD result = 1;
    WaitForSingleObject(process.hProcess, INFINITE);
    GetExitCodeProcess(process.hProcess, &result);
    CloseHandle(process.hProcess);
    return (int) result;
}
