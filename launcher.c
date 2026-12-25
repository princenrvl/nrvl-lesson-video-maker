// Starts app.py inside this process, so macOS sees one app with its own name, icon and permissions.
#include <dlfcn.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(void) {
    char path[PATH_MAX], root[PATH_MAX], file[PATH_MAX + 64];
    uint32_t size = sizeof path;
    if (_NSGetExecutablePath(path, &size) || !realpath(path, root)) return 1;
    *strstr(root, "/MacOS/") = 0;  // now .../Contents

    snprintf(file, sizeof file, "%s/Library/Logs/Lesson Video Maker.log", getenv("HOME"));
    freopen(file, "w", stderr);
    freopen(file, "a", stdout);

    snprintf(file, sizeof file, "%s/Resources/python", root);
    setenv("PYTHONHOME", file, 1);
    // Python must never write inside the app, because that would break its signature.
    snprintf(file, sizeof file, "%s/Library/Caches/Lesson Video Maker", getenv("HOME"));
    setenv("PYTHONPYCACHEPREFIX", file, 1);
    setenv("PYTHONNOUSERSITE", "1", 1);
    unsetenv("PYTHONPATH");

    snprintf(file, sizeof file, "%s/Resources/python/lib/libpython3.12.dylib", root);
    void *python = dlopen(file, RTLD_NOW | RTLD_GLOBAL);
    int (*start)(int, char **) = python ? (int (*)(int, char **))dlsym(python, "Py_BytesMain") : NULL;
    if (!start) return fprintf(stderr, "%s\n", dlerror()), 1;
    snprintf(file, sizeof file, "%s/Resources/app/app.py", root);
    char *arguments[] = {path, file, NULL};
    return start(2, arguments);
}
