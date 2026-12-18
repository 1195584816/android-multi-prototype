/* AndroidMulti launcher: runs the bundled Python with the app script.
 * Build:  x86_64-w64-mingw32-gcc -municode -O2 -s launcher.c res.o -o AndroidMulti.exe -mwindows -DGUI
 *         x86_64-w64-mingw32-gcc -municode -O2 -s launcher.c res.o -o amctl.exe
 * GUI variant  -> runtime\pythonw.exe -E -s app\manager\manager_app.py [args]
 * CLI variant  -> runtime\python.exe  -E -s app\manager\amctl.py [args], waits, returns exit code
 */
#include <windows.h>
#include <wchar.h>
#include <stdlib.h>

#ifdef GUI
#define PY L"runtime\\pythonw.exe"
#define SCRIPT L"app\\manager\\manager_app.py"
#else
#define PY L"runtime\\python.exe"
#define SCRIPT L"app\\manager\\amctl.py"
#endif

static void fail(const wchar_t *msg) {
#ifdef GUI
    MessageBoxW(NULL, msg, L"AndroidMulti", MB_ICONERROR);
#else
    fwprintf(stderr, L"%ls\n", msg);
#endif
}

/* Return pointer to the arguments part of the command line (after argv[0]). */
static const wchar_t *skip_arg0(const wchar_t *cmd) {
    const wchar_t *p = cmd;
    if (*p == L'"') {
        p++;
        while (*p && *p != L'"') p++;
        if (*p == L'"') p++;
    } else {
        while (*p && *p != L' ' && *p != L'\t') p++;
    }
    while (*p == L' ' || *p == L'\t') p++;
    return p;
}

int wmain(void) {
    wchar_t dir[MAX_PATH * 2];
    DWORD n = GetModuleFileNameW(NULL, dir, MAX_PATH * 2);
    if (n == 0 || n >= MAX_PATH * 2) { fail(L"Cannot locate program folder."); return 1; }
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) *slash = 0;

    wchar_t py[MAX_PATH * 2 + 64], script[MAX_PATH * 2 + 64];
    _snwprintf(py, MAX_PATH * 2 + 64, L"%ls\\%ls", dir, PY);
    _snwprintf(script, MAX_PATH * 2 + 64, L"%ls\\%ls", dir, SCRIPT);
    py[MAX_PATH * 2 + 63] = script[MAX_PATH * 2 + 63] = 0;
    if (GetFileAttributesW(py) == INVALID_FILE_ATTRIBUTES ||
        GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES) {
        fail(L"Program files are missing. Please reinstall AndroidMulti.");
        return 1;
    }

    const wchar_t *args = skip_arg0(GetCommandLineW());
    size_t len = wcslen(py) + wcslen(script) + wcslen(args) + 32;
    wchar_t *cmd = (wchar_t *)malloc(len * sizeof(wchar_t));
    if (!cmd) return 1;
    _snwprintf(cmd, len, L"\"%ls\" -E -s -X utf8 \"%ls\" %ls", py, script, args);
    cmd[len - 1] = 0;

    /* keep the app's own folder layout predictable */
    SetEnvironmentVariableW(L"ANDROIDMULTI_HOME", dir);

    STARTUPINFOW si; PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof si); si.cb = sizeof si;
    ZeroMemory(&pi, sizeof pi);
#ifdef GUI
    const wchar_t *cwd = dir;      /* GUI: start in the program folder */
#else
    const wchar_t *cwd = NULL;     /* command line: keep the user's current folder */
#endif
    if (!CreateProcessW(py, cmd, NULL, NULL, TRUE, 0, NULL, cwd, &si, &pi)) {
        fail(L"Cannot start the bundled Python.");
        free(cmd);
        return 1;
    }
    free(cmd);
    CloseHandle(pi.hThread);
#ifdef GUI
    CloseHandle(pi.hProcess);
    return 0;
#else
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    return (int)code;
#endif
}
