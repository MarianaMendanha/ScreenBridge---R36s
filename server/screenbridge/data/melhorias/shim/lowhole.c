/* Pocket Native 0.7.5 no ArchR (ScreenBridge Melhorias), dois ajustes:

   1. Memoria: a engine reserva 0x10000..12 GiB para o jogo, e o driver Mali
      (kbase) so mapeia abaixo de 8 GiB. Deixa um buraco de 512 MiB em
      7,5..8 GiB (o espelho de 0xE0000000.. do jogo) para o driver.

   2. Shaders inteiros: no Mali-G31 a 0.7.5 monta cada shader em partes
      (program pipelines) e as junta na hora de desenhar; o que ainda nao foi
      juntado fica de fora e o jogo pisca (Animal Crossing, 26/12/2026), e a
      tela "Preparing shaders" nao aparece. Sem os program pipelines (a engine
      ve OpenGL ES 3.0), ela liga cada programa inteiro e prepara todos antes
      de jogar, como a 0.6.5. PN_WHOLE_SHADERS=0 desliga.

   Compilar: zig cc -target aarch64-linux-gnu.2.17 -shared -fPIC -O2 -o liblowhole.so lowhole.c -ldl */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

/* 1. memoria */
static void *(*real_mmap)(void *, size_t, int, int, int, off_t);
void *mmap(void *a, size_t l, int p, int f, int fd, off_t o) {
    if (!real_mmap)
        real_mmap = (void *(*)(void *, size_t, int, int, int, off_t))dlvsym(RTLD_NEXT, "mmap", "GLIBC_2.17");
    void *r = real_mmap(a, l, p, f, fd, o);
    if (a == (void *)0x10000ul && l == 12884840448ul && r == a)
        munmap((void *)0x1E0000000ul, 0x20000000ul);
    return r;
}
void *mmap64(void *a, size_t l, int p, int f, int fd, off_t o) { return mmap(a, l, p, f, fd, o); }

/* 2. shaders inteiros */
typedef void *(*gpa_t)(const char *);
typedef const unsigned char *(*gs_t)(unsigned);
typedef void (*gi_t)(unsigned, int *);
static void *(*next_dlsym)(void *, const char *);
static gpa_t real_gpa;
static gs_t real_gs;
static gi_t real_gi;
static int whole = -1;
static __thread int inside;   /* what the driver looks up for itself stays real */

static int on(void) {
    if (whole < 0) {
        const char *e = getenv("PN_WHOLE_SHADERS");
        whole = !(e && e[0] == '0');
        if (whole) {
            void *h = dlopen("libGLESv2.so.2", RTLD_LAZY | RTLD_GLOBAL);
            if (!h) h = dlopen("libGLESv2.so", RTLD_LAZY | RTLD_GLOBAL);
            if (h) {
                real_gs = (gs_t)next_dlsym(h, "glGetString");
                real_gi = (gi_t)next_dlsym(h, "glGetIntegerv");
            }
            if (!real_gs || !real_gi) whole = 0;
        }
    }
    return whole;
}
static const unsigned char *my_gs(unsigned e) {
    if (e == 0x1F02 && !inside) return (const unsigned char *)"OpenGL ES 3.0 Mali-G31 (nopipe)";
    inside++;
    const unsigned char *r = real_gs(e);
    inside--;
    return r;
}
static void my_gi(unsigned e, int *v) {
    inside++;
    real_gi(e, v);
    inside--;
    if (e == 0x821C && v) *v = 0;   /* GL_MINOR_VERSION */
}
static void *wrap(const char *n, void *p) {
    if (!p || inside || !on()) return p;
    if (strstr(n, "ProgramPipeline") || strstr(n, "UseProgramStages")) return 0;
    if (!strcmp(n, "glGetString")) return (void *)my_gs;
    if (!strcmp(n, "glGetIntegerv")) return (void *)my_gi;
    return p;
}
static void *my_gpa(const char *n) {
    inside++;
    void *p = real_gpa(n);
    inside--;
    return wrap(n, p);
}
void *dlsym(void *h, const char *n) {
    if (!next_dlsym) next_dlsym = dlvsym(RTLD_NEXT, "dlsym", "GLIBC_2.17");
    void *p = next_dlsym(h, n);
    if (inside || !p || !n) return p;
    if (!strcmp(n, "eglGetProcAddress")) {
        if (!on()) return p;
        if (p != (void *)my_gpa && !real_gpa) real_gpa = (gpa_t)p;
        return (void *)my_gpa;
    }
    return wrap(n, p);
}
