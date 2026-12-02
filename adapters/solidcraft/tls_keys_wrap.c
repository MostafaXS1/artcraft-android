#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

/*
 * Android Bionic enforces PTHREAD_KEYS_MAX = 128 process-wide (shared across
 * ART, Bionic internals, GPU/Vulkan drivers, and native code). SolidCraft
 * defines 700+ `thread_local!` statics, exhausting Bionic's 128 keys and
 * aborting with `fatal runtime error: out of TLS keys, aborting`.
 *
 * Linked with `-Wl,--wrap=pthread_key_create`, `--wrap=pthread_key_delete`,
 * `--wrap=pthread_getspecific`, and `--wrap=pthread_setspecific`, this shim
 * multiplexes up to MAX_VKEYS simultaneous keys onto ONE real Bionic
 * pthread_key_t while preserving POSIX destructor semantics.
 */

extern int __real_pthread_key_create(pthread_key_t *key, void (*destructor)(void *));
extern int __real_pthread_key_delete(pthread_key_t key);
extern void *__real_pthread_getspecific(pthread_key_t key);
extern int __real_pthread_setspecific(pthread_key_t key, const void *value);

#define MAX_VKEYS 4096u
#define VKEY_TAG 0x40000000u
#define VKEY_MASK 0x0000ffffu
#define VKEY_GEN_SHIFT 16u
#define VKEY_GEN_MASK 0x3fffu
#define VKEY_DESTRUCTOR_ITERS 4

typedef void (*dtor_fn)(void *);

typedef struct {
    dtor_fn dtor;
    uint16_t gen;
    uint8_t active;
} VKeyMeta;

typedef struct {
    void **vals;
    uint16_t *gens;
    size_t cap;
} ThreadTls;

static pthread_once_t g_once = PTHREAD_ONCE_INIT;
static pthread_key_t g_master_key;
static int g_master_init_err = 0;

static pthread_mutex_t g_meta_lock = PTHREAD_MUTEX_INITIALIZER;
static VKeyMeta g_meta[MAX_VKEYS];
static uint32_t g_free_stack[MAX_VKEYS];
static uint32_t g_free_top = 0;
/* Start at slot 1 so a virtual key never equals Rust std's KEY_SENTVAL (0). */
static uint32_t g_next_slot = 1;

static void vkey_thread_exit(void *arg) {
    ThreadTls *tls = (ThreadTls *)arg;
    if (!tls) return;

    /* Re-attach while destructors run so destructors reading/writing other TLS keys see `tls`. */
    (void)__real_pthread_setspecific(g_master_key, tls);

    for (int iter = 0; iter < VKEY_DESTRUCTOR_ITERS; ++iter) {
        int called = 0;
        for (size_t i = 1; i < tls->cap && i < MAX_VKEYS; ++i) {
            void *val = tls->vals[i];
            if (!val) continue;

            pthread_mutex_lock(&g_meta_lock);
            uint8_t active = g_meta[i].active;
            dtor_fn dtor = g_meta[i].dtor;
            uint16_t key_gen = g_meta[i].gen;
            pthread_mutex_unlock(&g_meta_lock);

            if (!active || tls->gens[i] != key_gen || !dtor) {
                continue;
            }
            tls->vals[i] = NULL;
            dtor(val);
            called = 1;
        }
        if (!called) break;
    }

    (void)__real_pthread_setspecific(g_master_key, NULL);
    free(tls->vals);
    free(tls->gens);
    free(tls);
}

static void init_master_key(void) {
    g_master_init_err = __real_pthread_key_create(&g_master_key, vkey_thread_exit);
}

static int is_vkey(pthread_key_t key, uint32_t *slot_out, uint16_t *gen_out) {
    uint32_t raw = (uint32_t)key;
    if ((raw & 0x80000000u) || !(raw & VKEY_TAG)) return 0;
    uint32_t slot = raw & VKEY_MASK;
    if (slot == 0 || slot >= MAX_VKEYS) return 0;
    if (slot_out) *slot_out = slot;
    if (gen_out) *gen_out = (uint16_t)((raw >> VKEY_GEN_SHIFT) & VKEY_GEN_MASK);
    return 1;
}

int __wrap_pthread_key_create(pthread_key_t *key, void (*destructor)(void *)) {
    if (!key) return EINVAL;
    pthread_once(&g_once, init_master_key);
    if (g_master_init_err != 0) return g_master_init_err;

    pthread_mutex_lock(&g_meta_lock);
    uint32_t slot = 0;
    if (g_free_top > 0) {
        slot = g_free_stack[--g_free_top];
    } else if (g_next_slot < MAX_VKEYS) {
        slot = g_next_slot++;
    } else {
        pthread_mutex_unlock(&g_meta_lock);
        return EAGAIN;
    }
    uint16_t gen = (uint16_t)((g_meta[slot].gen + 1u) & VKEY_GEN_MASK);
    if (gen == 0) gen = 1;
    g_meta[slot].gen = gen;
    g_meta[slot].dtor = destructor;
    g_meta[slot].active = 1;
    pthread_mutex_unlock(&g_meta_lock);

    *key = (pthread_key_t)(VKEY_TAG | ((uint32_t)gen << VKEY_GEN_SHIFT) | slot);
    return 0;
}

int __wrap_pthread_key_delete(pthread_key_t key) {
    uint32_t slot = 0;
    uint16_t gen = 0;
    if (!is_vkey(key, &slot, &gen)) {
        return __real_pthread_key_delete(key);
    }
    pthread_mutex_lock(&g_meta_lock);
    if (!g_meta[slot].active || g_meta[slot].gen != gen) {
        pthread_mutex_unlock(&g_meta_lock);
        return EINVAL;
    }
    g_meta[slot].active = 0;
    g_meta[slot].dtor = NULL;
    if (g_free_top < MAX_VKEYS) {
        g_free_stack[g_free_top++] = slot;
    }
    pthread_mutex_unlock(&g_meta_lock);
    return 0;
}

void *__wrap_pthread_getspecific(pthread_key_t key) {
    uint32_t slot = 0;
    uint16_t gen = 0;
    if (!is_vkey(key, &slot, &gen)) {
        return __real_pthread_getspecific(key);
    }
    ThreadTls *tls = (ThreadTls *)__real_pthread_getspecific(g_master_key);
    if (!tls || slot >= tls->cap) return NULL;
    if (tls->gens[slot] != gen) return NULL;
    return tls->vals[slot];
}

int __wrap_pthread_setspecific(pthread_key_t key, const void *value) {
    uint32_t slot = 0;
    uint16_t gen = 0;
    if (!is_vkey(key, &slot, &gen)) {
        return __real_pthread_setspecific(key, value);
    }
    ThreadTls *tls = (ThreadTls *)__real_pthread_getspecific(g_master_key);
    if (!tls) {
        if (!value) return 0;
        tls = (ThreadTls *)calloc(1, sizeof(ThreadTls));
        if (!tls) return ENOMEM;
        if (__real_pthread_setspecific(g_master_key, tls) != 0) {
            free(tls);
            return ENOMEM;
        }
    }
    if (slot >= tls->cap) {
        size_t new_cap = tls->cap ? tls->cap : 64;
        while (new_cap <= slot) new_cap *= 2;
        if (new_cap > MAX_VKEYS) new_cap = MAX_VKEYS;
        void **new_vals = (void **)realloc(tls->vals, new_cap * sizeof(void *));
        if (!new_vals) return ENOMEM;
        tls->vals = new_vals;
        uint16_t *new_gens = (uint16_t *)realloc(tls->gens, new_cap * sizeof(uint16_t));
        if (!new_gens) return ENOMEM;
        tls->gens = new_gens;
        memset(tls->vals + tls->cap, 0, (new_cap - tls->cap) * sizeof(void *));
        memset(tls->gens + tls->cap, 0, (new_cap - tls->cap) * sizeof(uint16_t));
        tls->cap = new_cap;
    }
    tls->gens[slot] = gen;
    tls->vals[slot] = (void *)value;
    return 0;
}

