/* Native equivalent of os_spinLock.c's CLZ bitmap allocator. The SDK
 * reserves the low sixteen bits of word 1: 48 IDs in its selected CPU bank.
 * IRQ masking is per host thread, so serialize shared ownership explicitly. */
#include <pthread.h>
static pthread_mutex_t hgLockIdMutex = PTHREAD_MUTEX_INITIALIZER;
static u32 hgLockIdFree[2] = {0xffffffffu, 0xffff0000u};

s32 OS_GetLockID(void)
{
    s32 result = OS_LOCK_ID_ERROR;
    pthread_mutex_lock(&hgLockIdMutex);
    for (unsigned word = 0; word < 2; word++) {
        if (!hgLockIdFree[word]) continue;
        unsigned bit = (unsigned)__builtin_clz(hgLockIdFree[word]);
        hgLockIdFree[word] &= ~(0x80000000u >> bit);
        result = OSi_ANYP_LOCK_ID_START + word * 32 + bit;
        break;
    }
    pthread_mutex_unlock(&hgLockIdMutex);
    return result;
}

void OS_ReleaseLockID(u16 lockID)
{
    unsigned index = (unsigned)lockID - OSi_ANYP_LOCK_ID_START;
    SDK_ASSERT(index < 48);
    if (index >= 48) __builtin_trap();
    pthread_mutex_lock(&hgLockIdMutex);
    hgLockIdFree[index / 32] |= 0x80000000u >> (index % 32);
    pthread_mutex_unlock(&hgLockIdMutex);
}
