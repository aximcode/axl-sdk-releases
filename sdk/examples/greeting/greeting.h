/**
 * greeting.h -- the public header of the example library libgreeting.a.
 *
 * axl_add_library(greeting ... INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/greeting)
 * hands this directory to every image that links the library, so they
 * include it as <greeting.h> without naming the directory themselves.
 */

#ifndef GREETING_H
#define GREETING_H

void greeting_hello(const char *name);
void greeting_goodbye(const char *name);

#endif /* GREETING_H */
