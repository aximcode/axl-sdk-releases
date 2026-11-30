/**
 * greeting-goodbye.c -- the other member of the example library
 * libgreeting.a.
 *
 * greeting-demo.c never calls greeting_goodbye(), so the linker never pulls
 * this member into greeting-demo.efi: an image pays only for the library
 * members it uses.
 */

#include <axl.h>
#include <greeting.h>   /* axl-example: include greeting */

void
greeting_goodbye(
    const char *name
    )
{
    axl_printf("Goodbye, %s.\n", name);
}
