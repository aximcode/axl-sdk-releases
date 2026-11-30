/**
 * greeting-demo.c -- an image linking a static library built by the SDK's
 * CMake package.
 *
 *   axl_add_library(greeting greeting-hello.c greeting-goodbye.c
 *       INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/greeting)
 *   axl_add_app(greeting-demo greeting-demo.c LIBRARIES greeting)
 *
 * By hand, the same with axl-cc:
 *   axl-cc -c -Igreeting greeting-hello.c -o greeting-hello.o
 *   axl-cc -c -Igreeting greeting-goodbye.c -o greeting-goodbye.o
 *   axl-cc --archive -o libgreeting.a greeting-hello.o greeting-goodbye.o
 *   axl-cc -Igreeting greeting-demo.c libgreeting.a -o greeting-demo.efi
 */

#include <axl.h>
#include <greeting.h>   /* axl-example: include greeting */

int
main(int argc, char **argv)
{
    greeting_hello(argc > 1 ? argv[1] : "world");
    return 0;
}
