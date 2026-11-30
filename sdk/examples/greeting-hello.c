/**
 * greeting-hello.c -- one member of the example library libgreeting.a.
 *
 * Built by sdk/examples/CMakeLists.txt with axl_add_library(); see
 * greeting-demo.c for the image that links it.
 */

#include <axl.h>
#include <greeting.h>   /* axl-example: include greeting */

void
greeting_hello(
    const char *name
    )
{
    axl_printf("Hello, %s, from libgreeting.a!\n", name);
}
