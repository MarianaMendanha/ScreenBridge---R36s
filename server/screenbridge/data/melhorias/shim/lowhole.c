/* Pocket Native 0.7.5 no ArchR: a engine reserva 0x10000..12 GiB para o jogo,
   e o driver Mali (kbase) so mapeia abaixo de 8 GiB. Deixa um buraco de
   512 MiB em 7,5..8 GiB (o espelho de 0xE0000000.. do jogo) para o driver. */
typedef unsigned long size_t;
typedef long off_t;
extern void *dlsym(void *, const char *);
extern int munmap(void *, size_t);
#define RTLD_NEXT ((void *)-1l)
static void *(*real)(void *, size_t, int, int, int, off_t);
void *mmap(void *a, size_t l, int p, int f, int fd, off_t o) {
    if (!real) real = (void *(*)(void *, size_t, int, int, int, off_t))dlsym(RTLD_NEXT, "mmap");
    void *r = real(a, l, p, f, fd, o);
    if (a == (void *)0x10000ul && l == 12884840448ul && r == a)
        munmap((void *)0x1E0000000ul, 0x20000000ul);
    return r;
}
void *mmap64(void *a, size_t l, int p, int f, int fd, off_t o) { return mmap(a, l, p, f, fd, o); }
