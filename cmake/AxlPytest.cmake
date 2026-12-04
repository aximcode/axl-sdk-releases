# The integration tests written in Python (under test/, axltest) as
# CTest tests, registered at CTEST time the way gtest_discover_tests does it:
# `pytest --collect-only` with axltest's emitter (axltest/ctest.py documents
# the names, labels and the two forms -- each test on its own lease, and each
# file bundled on one).
#
# Included by a debug tree's axl-integration-ctest.cmake
# (cmake/AxlIntegrationTests.cmake.in) AFTER it has resolved the run's pool,
# and read from it: _src, _logs, _runlogs, _inner (a test's own limit),
# AXL_IT_TERM, AXL_IT_COSTED, _pool_mode, _sock, _pool_said, and the three
# set just before the include: _axl_it_arch (X64|AARCH64), _axl_arch
# (x64|aa64), _axl_python. Sourced from the checkout, not configured, so an
# edit here needs no reconfigure.
#
# Every test gets:
#   WORKING_DIRECTORY test (pytest.ini's directory)
#   SKIP_RETURN_CODE  77 -- axltest's exit when every selected test skipped
#                     (a needs() tool missing; a pool miss is a FAILURE)
#   TIMEOUT           the test limit (AXL_IT_TIMEOUT, default 900) with
#                     AXL_IT_TERM: a TERM first, which the plugin turns into
#                     an interrupt, so the lease is released
#   COST              its est, until ctest has measured it (AXL_IT_COSTED)
#   ENVIRONMENT       AXL_PYTEST_PREBUILT=1 (pytest.prep built every
#                     builds() goal), AXL_PYTEST_LOGDIR (the run's logs),
#                     AXL_TEST_TIMEOUT (the limit, as gate.check-test-est
#                     reads it), AXL_PYTEST_POOL_SOCK (THE POOL, below),
#                     AXL_PYTEST_CACHE (the skip cache's directory: the bash
#                     cache's, _cache; set and EMPTY when AXL_IT_CACHE=0
#                     turned it off -- axltest/cache.py), and for a guest
#                     test AXL_POOL_CODE_ID (THE CODE, below)
#   FIXTURES_REQUIRED pytest.prep; also integration.pool when the run has it
#   RESOURCE_GROUPS   a guest test: one slot of guest_<class>_<arch>, so
#                     ctest -j runs as many at once as the class has guests
#
# The registration is cached in the tree's log directory, regenerated when
# the set of .py files in the pytest tree or of src/ modules changes,
# or any of those files, pytest.ini, test/pool/classes.toml, the poolclient
# package, the agent client or this file is newer than the cached output.

set(_py_dir "${_src}/test")
# Seams for the registration's own tests: AXL_PYTEST_DIR, a pytest root to
# register INSTEAD of the real one (gate.check-test-est's test hands it a
# stub); AXL_PYTEST_PYTHON, the interpreter to register with (one without
# pytest shows the pytest.unavailable path).
if(DEFINED ENV{AXL_PYTEST_DIR} AND NOT "$ENV{AXL_PYTEST_DIR}" STREQUAL "")
    set(_py_dir "$ENV{AXL_PYTEST_DIR}")
endif()
if(DEFINED ENV{AXL_PYTEST_PYTHON} AND NOT "$ENV{AXL_PYTEST_PYTHON}" STREQUAL "")
    set(_axl_python "$ENV{AXL_PYTEST_PYTHON}")
endif()
set(_pgen "${_logs}/axl-pytest-tests.cmake")
set(_pgenlist "${_logs}/axl-pytest-tests.list")
set(_pstamp "${_logs}/axl-pytest-tests.stamp")
file(GLOB_RECURSE _pyfiles "${_py_dir}/*.py")
list(FILTER _pyfiles EXCLUDE REGEX "/__pycache__/")
# Not the pytest tree (axltest.runner.select.layout.NOT_PY; pytest.ini's
# norecursedirs): the bash tests, the fuzz build, the pool client, hw dumps.
list(FILTER _pyfiles EXCLUDE REGEX "^${_py_dir}/(integration|fuzz|pool|fixtures)/")
list(SORT _pyfiles)
# What the collection READS beyond the .py files: the classes file (guest()
# is checked against it), the src/ module list (module() is), and the pool
# client and agent client the plugin imports. A module dir added or removed
# changes the set; an edited file is newer than the stamp.
file(GLOB _py_srcdirs LIST_DIRECTORIES true "${_src}/src/*")
list(FILTER _py_srcdirs EXCLUDE REGEX "\\.[A-Za-z]+$")
file(GLOB _py_deps "${_src}/test/pool/poolclient/*.py")
list(APPEND _py_deps "${_src}/test/pool/classes.toml" "${_src}/test/integration/lib/axl_agent.py")
list(SORT _py_srcdirs)
list(SORT _py_deps)
string(SHA256 _pset "${_py_dir};${_pyfiles};${_axl_python};${_py_srcdirs};${_py_deps}")
set(_pfresh FALSE)
if(EXISTS "${_pgen}" AND EXISTS "${_pgenlist}" AND EXISTS "${_pstamp}")
    file(READ "${_pgenlist}" _poldset)
    if(_poldset STREQUAL _pset)
        set(_pfresh TRUE)
        foreach(_f IN LISTS _pyfiles _py_deps ITEMS "${_py_dir}/pytest.ini" "${CMAKE_CURRENT_LIST_FILE}")
            if("${_f}" IS_NEWER_THAN "${_pstamp}")
                set(_pfresh FALSE)
                break()
            endif()
        endforeach()
    endif()
endif()

if(NOT _pfresh)
    execute_process(COMMAND "${_axl_python}" -c "import pytest"
        RESULT_VARIABLE _prc OUTPUT_QUIET ERROR_QUIET)
    if(NOT _prc EQUAL 0)
        # No pytest for this interpreter: said by a test, never by a
        # registration that silently has none. On CI (CI set at ctest time:
        # the runners guarantee pytest) it FAILS -- a runner without it would
        # otherwise certify a suite that ran none of these. Elsewhere it SKIPS.
        if(DEFINED ENV{CI} AND NOT "$ENV{CI}" STREQUAL "")
            set(_pu_rc 1)
            set(_pu_word "FAIL")
        else()
            set(_pu_rc 77)
            set(_pu_word "SKIP")
        endif()
        # The result line first (scripts/ctest-report.py reads it, as axltest
        # prints one for every pytest test), then the reason.
        add_test(pytest.unavailable bash -c
            "echo '  pytest.unavailable ${_pu_word} 0s (no pytest for ${_axl_python}: the Python integration tests are not registered)'; echo '${_pu_word}: no pytest for ${_axl_python}: the Python integration tests (test/) are not registered; install them (python3 -m pip install -r test/requirements.txt)' >&2; exit ${_pu_rc}")
        set_tests_properties(pytest.unavailable PROPERTIES LABELS "integration;pytest" SKIP_RETURN_CODE 77)
        return()
    endif()
    string(RANDOM LENGTH 12 _prnd)
    set(_ptmp "${_pgen}.${_prnd}.tmp")
    set(_perr "${_logs}/axl-pytest-discover.${_prnd}.err")
    file(TOUCH "${_pstamp}.${_prnd}")
    execute_process(
        COMMAND "${_axl_python}" -m pytest --collect-only -q -p no:cacheprovider
                "--axl-arch=${_axl_it_arch}" "--axl-emit-ctest=${_ptmp}"
        WORKING_DIRECTORY "${_py_dir}"
        OUTPUT_FILE "${_perr}"
        ERROR_FILE "${_perr}"
        RESULT_VARIABLE _prc)
    if(_prc EQUAL 0 AND EXISTS "${_ptmp}")
        file(RENAME "${_ptmp}" "${_pgen}")
        file(WRITE "${_pgenlist}" "${_pset}")
        file(RENAME "${_pstamp}.${_prnd}" "${_pstamp}")
        file(REMOVE "${_perr}")
    else()
        file(REMOVE "${_ptmp}" "${_pstamp}.${_prnd}")
        # A registration that fails must not read as "no Python tests".
        add_test(pytest.discovery-failed bash -c
            "echo '  pytest.discovery-failed FAIL 0s (pytest --collect-only --axl-emit-ctest failed, exit ${_prc})'; echo 'pytest --collect-only --axl-emit-ctest failed (exit ${_prc}):' >&2; cat \"$0\" >&2; exit 1"
            "${_perr}")
        set_tests_properties(pytest.discovery-failed PROPERTIES LABELS "integration;pytest")
        return()
    endif()
endif()

set(AXL_PYTEST_CMD "${_axl_python}" -m pytest -q -p no:cacheprovider "--axl-arch=${_axl_it_arch}"
    --axl-retry=1)
set(AXL_PYTEST_ALL "")
set(AXL_PYTEST_COST "")
set(AXL_PYTEST_GUEST "")
set(AXL_PYTEST_BUILDS "")
set(AXL_PYTEST_SDK 0)
include("${_pgen}")

# THE POOL A GUEST TEST LEASES FROM. A pytest test has no booted fallback, so
# it never goes without a pool by accident: the run's pool when it has one
# (AXL_IT_POOL=1|auto|PATH resolved above); otherwise -- AXL_IT_POOL unset, or
# auto with a service that did not answer -- the user's service socket, as
# auto resolves it, so the test leases and FAILS with the reason if it cannot.
# Only an explicit AXL_IT_POOL=0|off empties it, and the test FAILS saying
# who turned it off (AXL_PYTEST_POOL_OFF; axltest/plugin.py).
set(_py_off "")
if(_pool_said MATCHES "^pool: off \\(([^)]*)\\)")
    set(_py_off "${CMAKE_MATCH_1}")
endif()
if(NOT _py_off STREQUAL "")
    set(_py_sock "")
    set(_py_pool_env "AXL_PYTEST_POOL_SOCK=;AXL_PYTEST_POOL_OFF=${_py_off}")
else()
    if(NOT _pool_mode STREQUAL "")
        set(_py_sock "${_sock}")
    else()
        set(_py_sock "${_default_sock}")   # the registration's, from defaults.py
    endif()
    set(_py_pool_env "AXL_PYTEST_POOL_SOCK=${_py_sock}")
endif()
# THE CODE THE POOL RUNS (docs/AXL-Test-Phase2-Design.md §4.4): told to every
# guest test as AXL_POOL_CODE_ID, asked once, of the socket it leases from
# (axl_pool_code, the bash tests' query) -- the run's own answer when that is
# the run's pool socket. Always set, EMPTY with no answer or the pool off: a
# stray variable cannot stand in. axltest holds each lease to it.
# The guest tests, as name;class pairs parsed once (the code and the slots below).
set(_py_guests "")
set(_py_gclasses "")
foreach(_g IN LISTS AXL_PYTEST_GUEST)
    string(FIND "${_g}" "=" _eq REVERSE)
    string(SUBSTRING "${_g}" 0 ${_eq} _gname)
    math(EXPR _eq "${_eq} + 1")
    string(SUBSTRING "${_g}" ${_eq} -1 _gclass)
    list(APPEND _py_guests "${_gname}")
    list(APPEND _py_gclasses "${_gclass}")
endforeach()
# Asked only when a guest test will read it, and not of a service this
# registration already found unavailable (the run's pool check said so).
set(_py_code "")
if(_py_guests AND NOT _py_sock STREQUAL "")
    if(DEFINED _pool_code)
        set(_py_code "${_pool_code}")       # the run's pool: its socket, already asked
    elseif(EXISTS "${_py_sock}" AND NOT _pool_said MATCHES "^pool: unavailable")
        axl_pool_code(_py_code "${_py_sock}")
    endif()
endif()
# Each test's est, for its ENVIRONMENT (AXL_PYTEST_EST: what gate.check-test-est
# grades, as it grades a bash test's est=) and its COST below.
foreach(_c IN LISTS AXL_PYTEST_COST)
    string(FIND "${_c}" "=" _eq REVERSE)
    string(SUBSTRING "${_c}" 0 ${_eq} _cname)
    math(EXPR _eq "${_eq} + 1")
    string(SUBSTRING "${_c}" ${_eq} -1 _cost)
    string(MAKE_C_IDENTIFIER "${_cname}" _cid)
    set(_pyest_${_cid} "${_cost}")
endforeach()
# THE SKIP CACHE: the bash tests' directory, so one --no-cache / AXL_IT_CACHE=0
# and one AXL_IT_CACHE_DIR cover both. Always set: EMPTY is "off", so a
# caller's stray AXL_PYTEST_CACHE cannot turn it on.
set(_py_cache "")
if(NOT "$ENV{AXL_IT_CACHE}" STREQUAL "0" AND DEFINED _cache)
    set(_py_cache "${_cache}")
endif()
foreach(_t IN LISTS AXL_PYTEST_ALL)
    string(MAKE_C_IDENTIFIER "${_t}" _cid)
    set(_tcode "")
    if("${_t}" IN_LIST _py_guests)
        set(_tcode ";AXL_POOL_CODE_ID=${_py_code}")
    endif()
    set_tests_properties("${_t}" PROPERTIES
        WORKING_DIRECTORY "${_py_dir}"
        SKIP_RETURN_CODE 77
        TIMEOUT ${_inner} ${AXL_IT_TERM}
        ENVIRONMENT "AXL_PYTEST_PREBUILT=1;AXL_PYTEST_LOGDIR=${_runlogs};AXL_TEST_TIMEOUT=${_inner};AXL_PYTEST_EST=${_pyest_${_cid}};AXL_PYTEST_CACHE=${_py_cache};${_py_pool_env}${_tcode}"
        FIXTURES_REQUIRED pytest.prep)
endforeach()
foreach(_c IN LISTS AXL_PYTEST_COST)
    string(FIND "${_c}" "=" _eq REVERSE)
    string(SUBSTRING "${_c}" 0 ${_eq} _cname)
    math(EXPR _eq "${_eq} + 1")
    string(SUBSTRING "${_c}" ${_eq} -1 _cost)
    if(NOT _cname IN_LIST AXL_IT_COSTED)
        set_tests_properties("${_cname}" PROPERTIES COST ${_cost})
    endif()
endforeach()
list(LENGTH _py_guests _ng)
if(_ng GREATER 0)
    math(EXPR _ng "${_ng} - 1")
endif()
foreach(_i RANGE ${_ng})
    if(NOT _py_guests)
        break()
    endif()
    list(GET _py_guests ${_i} _gname)
    list(GET _py_gclasses ${_i} _gclass)
    # A slot whenever the test leases at all and the classes gave a resource
    # spec: ctest -j then never asks for more guests than the class has.
    # A bundle names every class its tests lease (one lease per class): one
    # group needing a slot of each.
    if(NOT _py_sock STREQUAL "" AND _spec_rc EQUAL 0)
        string(REPLACE "," ";" _gclasses "${_gclass}")
        set(_ggroup "")
        foreach(_c IN LISTS _gclasses)
            list(APPEND _ggroup "guest_${_c}_${_axl_arch}:1")
        endforeach()
        string(REPLACE ";" "," _ggroup "${_ggroup}")
        set_tests_properties("${_gname}" PROPERTIES RESOURCE_GROUPS "${_ggroup}")
    endif()
    # integration.pool: the run's pool check, or the line saying why the run
    # is not pooled -- either way what a selection of these should print.
    if(NOT _pool_mode STREQUAL "" OR NOT _pool_said STREQUAL "")
        set_tests_properties("${_gname}" PROPERTIES FIXTURES_REQUIRED "pytest.prep;integration.pool")
    endif()
endforeach()

# The builds() goals, once per run, before any test (ninja must not run twice
# in one tree). A selection of no test with goals still registers the step.
list(REMOVE_DUPLICATES AXL_PYTEST_BUILDS)
if(AXL_PYTEST_BUILDS)
    add_test(pytest.prep "${_src}/scripts/axl-build.sh" "ARCH=${_axl_arch}" ${AXL_PYTEST_BUILDS})
else()
    add_test(pytest.prep bash -c "echo 'pytest.prep: no builds() goal'")
endif()
set_tests_properties(pytest.prep PROPERTIES LABELS prep FIXTURES_SETUP pytest.prep
    WORKING_DIRECTORY "${_src}" TIMEOUT 3600)
# ...then the staged SDK, when a selected test reads it (sdk(): axltest/plugin.py):
# the bash prep's own restage (lib/suite-prep.sh), after the builds -- or a
# src/ edit leaves such a test grading the previous build's library.
if(AXL_PYTEST_SDK)
    add_test(pytest.prep.sdk "${_src}/scripts/install.sh" --arch all --cpp)
    set_tests_properties(pytest.prep.sdk PROPERTIES LABELS prep FIXTURES_SETUP pytest.prep
        DEPENDS pytest.prep WORKING_DIRECTORY "${_src}" TIMEOUT 3600)
endif()
