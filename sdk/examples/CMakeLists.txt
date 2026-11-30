cmake_minimum_required(VERSION 3.20)
# C and CXX. The C++ examples were unreachable from this build for as long as
# it said `C` alone -- check-examples compiled them, so they were not DEAD, but
# the build system a consumer copies had no C++ path at all.
project(axl-examples C CXX)

# Locate the AXL SDK. If it's installed at a non-standard prefix,
# invoke cmake with -DCMAKE_PREFIX_PATH=/path/to/axl-sdk.
find_package(axl REQUIRED)

axl_add_app(hello hello.c)
axl_add_app(radix-demo radix-demo.c)
axl_add_app(ring-buf-demo ring-buf-demo.c)
axl_add_app(cancellable-demo cancellable-demo.c)
axl_add_app(event-demo event-demo.c)
axl_add_app(runtime-demo runtime-demo.c)

# A static library linked by an image. The image gets the library's INCLUDES
# with it, and pulls only the members it uses (greeting-demo never calls
# greeting_goodbye, so that member stays out of greeting-demo.efi).
axl_add_library(greeting greeting-hello.c greeting-goodbye.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/greeting)
axl_add_app(greeting-demo greeting-demo.c LIBRARIES greeting)

# C++ examples. All four build identically -- containers.cpp used to need a
# HOSTED keyword for std::vector / std::string / std::map, and there is one
# C++ mode now, so the keyword was removed and passing it is an error.
axl_add_app(hello-cxx hello.cpp)
axl_add_app(cxx-errors cxx-errors.cpp)
axl_add_app(cxx-streams cxx-streams.cpp)
axl_add_app(containers containers.cpp)
