# test/ -- the unit test binaries (AxlTest*.efi), which test-axl.sh boots.
# Laid out module first (docs/AXL-Test-Runner-Port-Design.md §17): each
# binary's source lives in its module's directory, test/<module>/ (or
# test/net/<feature>/, test/tools/<tool>/), beside that module's pytest files.

# The extra include directories come from ONE interface library linked after
# axl_flags (searched after the common ones). A test includes its framework
# and shared helpers by name (test/), and anything else by its path from the
# checkout or test/ ("src/fs/axl-fs-internal.h", "gfx/fixtures/x.h"), so a
# test's directory depth never changes what an include finds.
add_library(axl_unit_test_includes INTERFACE)
target_include_directories(axl_unit_test_includes INTERFACE
    ${CMAKE_SOURCE_DIR}/test ${CMAKE_SOURCE_DIR}
    ${CMAKE_SOURCE_DIR}/src/ata ${CMAKE_SOURCE_DIR}/src/hii)

# The binaries, as the Makefile's BUILD_TEST linked them (LINK_EFI_TEST): the
# test CRT0 -- entry stub, relocator, debug info, but NOT the AXL application
# CRT0 -- the test, then anything it shares with a tool. Name, source (from test/):
set(AXL_UNIT_TESTS
    AxlTestMem mem/axl-test-mem
    AxlTestString data/axl-test-string
    AxlTestIO stream/axl-test-io
    AxlTestLog log/axl-test-log
    AxlTestData data/axl-test-data
    AxlTestUtil util/axl-test-util
    AxlTestLoop loop/axl-test-loop
    AxlTestTask task/axl-test-task
    AxlTestNet net/axl-test-net
    AxlTestSmbus smbus/axl-test-smbus
    AxlTestIpmi ipmi/axl-test-ipmi
    AxlTestPlatform util/axl-test-platform
    AxlTestEvent event/axl-test-event
    AxlTestCpuIdle runtime/axl-test-cpu-idle
    AxlTestRuntime runtime/axl-test-runtime
    AxlTestXml data/axl-test-xml
    AxlTestFsProvider fs/axl-test-fs-provider
    AxlTestGfx gfx/axl-test-gfx
    AxlTestTruetype gfx/axl-test-truetype
    AxlTestPixmap gfx/axl-test-pixmap
    AxlTestMath math/axl-test-math
    AxlTestInput input/axl-test-input
    AxlTestFileView fs/axl-test-file-view
    AxlTestPieceTree data/axl-test-piece-tree
    AxlTestFind data/axl-test-find
    AxlTestVterm vterm/axl-test-vterm
    AxlTestDriver util/axl-test-driver
    AxlTestCursor gfx/axl-test-cursor
    AxlTestCompositor gfx/axl-test-compositor
    AxlTestGfxRegion gfx/axl-test-gfx-region
    AxlTestCrypto net/crypto/axl-test-crypto
    AxlTestJose net/jose/axl-test-jose
    AxlTestNvme nvme/axl-test-nvme
    AxlTestAta ata/axl-test-ata
    AxlTestScsi scsi/axl-test-scsi
    AxlTestSmart smart/axl-test-smart
    AxlTestHii hii/axl-test-hii
    AxlTestAuth net/crypto/axl-test-auth
    AxlTestFw fw/axl-test-fw
    AxlTestPack pack/axl-test-pack
    AxlTestReplace fs/axl-test-replace
    AxlTest9p 9p/axl-test-9p
    AxlTestJsonConformance data/axl-test-json-conformance
    AxlTestSsh net/ssh/axl-test-ssh
    AxlTestEd25519 net/crypto/axl-test-ed25519
    AxlTestJsonCorpus data/axl-test-json-corpus
    AxlTestSshHostKey net/ssh/axl-test-ssh-host-key
    AxlTestSshHostKeyWeak net/ssh/axl-test-ssh-host-key-weak
    AxlTestConsoleShare util/axl-test-console-share
    AxlTestSshdBind tools/sshd/axl-test-sshd-bind
    AxlTestSshdConf tools/sshd/axl-test-sshd-conf
    AxlTestSshdSftp tools/sshd/axl-test-sshd-sftp
)
set(AXL_TEST_EXTRA_AxlTestSshdBind axl_obj_tools_sshd_bind)
set(AXL_TEST_EXTRA_AxlTestSshdConf axl_obj_tools_sshd_conf axl_obj_tools_sshd_bind axl_obj_tools_sshd_svc)
set(AXL_TEST_EXTRA_AxlTestSshdSftp axl_obj_tools_sshd_sftp_codec axl_obj_tools_sshd_sftp)
list(LENGTH AXL_UNIT_TESTS _n)
math(EXPR _last "${_n} - 1")

# Each listed source on its own: each binary links its own object. A test
# source no entry names would compile nothing and run nowhere, so finding one
# is a configure error, not a silent skip.
set(_listed "")
foreach(_i RANGE 1 ${_last} 2)
    list(GET AXL_UNIT_TESTS ${_i} _path)
    list(APPEND _listed ${_path}.c)
endforeach()
file(GLOB_RECURSE _found CONFIGURE_DEPENDS RELATIVE ${CMAKE_CURRENT_SOURCE_DIR} axl-test-*.c)
list(FILTER _found EXCLUDE REGEX "^(integration|fuzz)/")
foreach(_src IN LISTS _found)
    if(NOT _src IN_LIST _listed)
        message(FATAL_ERROR "test/${_src}: a unit test source no AXL_UNIT_TESTS entry names -- "
                            "add `AxlTest<Name> ${_src}` (without .c) to test/CMakeLists.txt")
    endif()
endforeach()
foreach(_src IN LISTS _listed)
    axl_obj_name(_n ${_src})
    axl_object(${_n} BUGPRONE ${_src})
    target_link_libraries(${_n} PRIVATE axl_unit_test_includes)
endforeach()
foreach(_i RANGE 0 ${_last} 2)
    math(EXPR _j "${_i} + 1")
    list(GET AXL_UNIT_TESTS ${_i} _name)
    list(GET AXL_UNIT_TESTS ${_j} _stem)
    axl_obj_name(_obj ${_stem}.c)
    axl_efi_image(axl_image_${_name} EFI ${_name}.efi SUBSYSTEM 10
        OBJECTS ${AXL_CRT0_DRIVER} ${_obj} ${AXL_TEST_EXTRA_${_name}}
        LINK_FLAGS -u _axl_log_vdispatch)
endforeach()

# gate.check-minimal-size's probe and its control (scripts/check-minimal-size.py):
# a thin launcher, linked as `axl-cc --minimal-runtime=args,log` links one --
# the minimal CRT0, then -u for argv and for the log engine, nothing else. The
# control names what the probe must not carry, so the gate can show it sees it.
axl_object(axl_obj_test_runtime_minimal_size_probe BUGPRONE runtime/fixtures/minimal-size-probe.c)
axl_object_variant(axl_obj_test_runtime_minimal_size_probe_ctl BUGPRONE
    runtime/fixtures/minimal-size-probe.c MINIMAL_SIZE_PROBE_CONTROL)
foreach(_img minimal-size-probe minimal-size-probe-ctl)
    string(REPLACE "-" "_" _t ${_img})
    axl_efi_image(axl_image_${_t} EFI ${_img}.efi SUBSYSTEM 10
        OBJECTS ${AXL_CRT0_MINIMAL} axl_obj_test_runtime_${_t}
        LINK_FLAGS -u _axl_log_vdispatch -u _axl_args_init)
endforeach()
