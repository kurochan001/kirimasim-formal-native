# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
cmake_minimum_required(VERSION 3.28)
project(kirimasim_formal_native VERSION 0.1.0 LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_CXX_SCAN_FOR_MODULES OFF)
include(FetchContent)
find_package(Threads REQUIRED)

# An existing kirimasim Ninja build can supply the same static slang library.
set(KIRIMASIM_BUILD "" CACHE PATH "Existing kirimasim build with pinned slang and mimalloc disabled")
set(Z3_ROOT "" CACHE PATH "Z3 5.3.3 prefix containing include/ and lib/")
set(SLANG_REV 1340a98f4ff8bf99fbde96724772d7c2caace103)
if(KIRIMASIM_BUILD)
  # The imported archive and its headers must agree on e.g. NDEBUG.
  if(NOT EXISTS "${KIRIMASIM_BUILD}/CMakeCache.txt")
    message(FATAL_ERROR "KIRIMASIM_BUILD has no CMakeCache.txt: ${KIRIMASIM_BUILD}")
  endif()
  load_cache("${KIRIMASIM_BUILD}" READ_WITH_PREFIX kirimasim_
    CMAKE_BUILD_TYPE SLANG_USE_THREADS SLANG_USE_MIMALLOC BUILD_SHARED_LIBS)
  if(NOT kirimasim_CMAKE_BUILD_TYPE OR NOT CMAKE_BUILD_TYPE STREQUAL kirimasim_CMAKE_BUILD_TYPE)
    message(FATAL_ERROR
      "KIRIMASIM_BUILD requires matching, explicit CMAKE_BUILD_TYPE values "
      "(kirimasim='${kirimasim_CMAKE_BUILD_TYPE}', native='${CMAKE_BUILD_TYPE}')")
  endif()
  # Keep the imported archive consistent with the static/threaded compile
  # definitions below. A mimalloc-enabled build also needs a separate library.
  if(kirimasim_SLANG_USE_MIMALLOC)
    message(FATAL_ERROR "KIRIMASIM_BUILD requires SLANG_USE_MIMALLOC=OFF")
  endif()
  if(DEFINED kirimasim_SLANG_USE_THREADS AND NOT kirimasim_SLANG_USE_THREADS)
    message(FATAL_ERROR "KIRIMASIM_BUILD requires SLANG_USE_THREADS=ON")
  endif()
  if(kirimasim_BUILD_SHARED_LIBS)
    message(FATAL_ERROR "KIRIMASIM_BUILD requires BUILD_SHARED_LIBS=OFF")
  endif()
  set(deps "${KIRIMASIM_BUILD}/_deps")
  find_package(Git REQUIRED)
  execute_process(COMMAND "${GIT_EXECUTABLE}" -C "${deps}/slang-src" rev-parse HEAD
    OUTPUT_VARIABLE actual OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY)
  if(NOT actual STREQUAL SLANG_REV)
    message(FATAL_ERROR "Expected slang ${SLANG_REV}, found ${actual}")
  endif()
  add_library(slang::slang STATIC IMPORTED)
  set_target_properties(slang::slang PROPERTIES
    IMPORTED_LOCATION "${deps}/slang-build/lib/libsvlang.a"
    INTERFACE_COMPILE_DEFINITIONS "SLANG_STATIC_DEFINE;SLANG_USE_THREADS;BOOST_REGEX_STANDALONE"
    INTERFACE_INCLUDE_DIRECTORIES "${deps}/slang-src/include;${deps}/slang-build/source;${deps}/slang-src/external;${deps}/fmt-src/include;${deps}/boost_regex-src/include;${deps}/tomlplusplus-src/include")
else()
  foreach(opt INCLUDE_TESTS INCLUDE_TOOLS INCLUDE_EXAMPLES INCLUDE_INSTALL USE_MIMALLOC)
    set(SLANG_${opt} OFF CACHE BOOL "" FORCE)
  endforeach()
  FetchContent_Declare(slang SYSTEM GIT_REPOSITORY https://github.com/kurochan001/slang.git GIT_TAG ${SLANG_REV})
  FetchContent_MakeAvailable(slang)
endif()
if(Z3_ROOT)
  # Search the requested prefix on each configure. Use private names so
  # legacy Z3_INC and Z3_LIB cache entries cannot override a new Z3_ROOT.
  find_path(kf_z3_include z3++.h PATHS "${Z3_ROOT}/include" NO_DEFAULT_PATH NO_CACHE REQUIRED)
  find_library(kf_z3_library z3 PATHS "${Z3_ROOT}/lib" NO_DEFAULT_PATH NO_CACHE REQUIRED)
  add_library(kf_z3 UNKNOWN IMPORTED)
  set_target_properties(kf_z3 PROPERTIES IMPORTED_LOCATION "${kf_z3_library}" INTERFACE_INCLUDE_DIRECTORIES "${kf_z3_include}")
else()
  set(Z3_USE_LIB_GMP OFF CACHE BOOL "" FORCE)
  set(Z3_BUILD_EXECUTABLE OFF CACHE BOOL "" FORCE)
  set(Z3_BUILD_TEST_EXECUTABLES OFF CACHE BOOL "" FORCE)
  set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)
  set(Z3_INCLUDE_GIT_HASH OFF CACHE BOOL "" FORCE)
  set(Z3_INCLUDE_GIT_DESCRIBE OFF CACHE BOOL "" FORCE)
  FetchContent_Declare(z3 GIT_REPOSITORY https://github.com/Z3Prover/z3.git
    GIT_TAG 430d19e697e2ec9bad79ff210d41b4a7a5fcfa3e)
  FetchContent_MakeAvailable(z3)
  add_library(kf_z3 ALIAS libz3)
endif()
add_executable(kirimasim-formal-native
  src/main.cpp src/frontend.cpp src/hierarchy.cpp src/nets.cpp src/memory.cpp src/moment.cpp src/range.cpp src/bits.cpp src/place.cpp src/sequence.cpp src/automaton.cpp src/property.cpp src/dependencies.cpp src/cycles.cpp src/reset.cpp src/cone.cpp src/encoding.cpp src/unknown.cpp src/witness.cpp src/search.cpp
  src/induction.cpp src/k_induction.cpp src/pdr.cpp src/paths.cpp src/relations.cpp src/invariant.cpp src/report.cpp
  src/helper.cpp src/late.cpp src/text.cpp src/xvalues.cpp
  src/budget.cpp src/signals.cpp)
target_compile_definitions(kirimasim-formal-native PRIVATE
  KF_VERSION="${PROJECT_VERSION}" KF_SLANG_REV="${SLANG_REV}")
option(KF_WARNINGS_AS_ERRORS "Treat warnings in the checker as errors" OFF)
option(KF_SANITIZERS "Check the native code with ASan and UBSan" OFF)
set_target_properties(kirimasim-formal-native PROPERTIES COMPILE_WARNING_AS_ERROR "${KF_WARNINGS_AS_ERRORS}")
target_compile_options(kirimasim-formal-native PRIVATE -Wall -Wextra)
if(KF_SANITIZERS)
  target_compile_options(kirimasim-formal-native PRIVATE
    -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer)
  target_link_options(kirimasim-formal-native PRIVATE -fsanitize=address,undefined)
endif()
target_link_libraries(kirimasim-formal-native PRIVATE slang::slang kf_z3 Threads::Threads ${CMAKE_DL_LIBS})
if(NOT Z3_ROOT)
  target_include_directories(kirimasim-formal-native SYSTEM PRIVATE
    "${z3_SOURCE_DIR}/src/api" "${z3_SOURCE_DIR}/src/api/c++" "${z3_BINARY_DIR}/src/api")
endif()
include(CTest)
if(BUILD_TESTING)
  find_package(Python3 3.12 COMPONENTS Interpreter REQUIRED)
  add_test(NAME native-source-files COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/source_files.py"
    "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-smoke COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/smoke.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-random-diff COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/random_diff.py"
    $<TARGET_FILE:kirimasim-formal-native> 300 1)
  add_test(NAME native-cli COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/cli.py"
    $<TARGET_FILE:kirimasim-formal-native> "${PROJECT_VERSION}" "${SLANG_REV}")
  add_test(NAME native-budget COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/budget.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-induction COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/induction.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-k-induction COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/k_induction.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-invariants COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/invariants.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-relations COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/relations.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-long-proofs COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/long_proofs.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-helpers COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/helpers.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-k-resets COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/k_resets.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-k-together COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/k_together.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-random-induction COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/random_induction.py"
    $<TARGET_FILE:kirimasim-formal-native> 100 1)
  add_test(NAME native-vectors COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/vectors.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-vector-diff COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/vector_diff.py"
    $<TARGET_FILE:kirimasim-formal-native> 120 1)
  add_test(NAME native-combinational COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/combinational.py"
    $<TARGET_FILE:kirimasim-formal-native> 40 1)
  add_test(NAME native-partial COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/partial.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-operators COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/operators.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-procedural COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/procedural.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-declarations COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/declarations.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-positions COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/positions.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-cones COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/cones.py"
    "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-structure COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/structure.py"
    $<TARGET_FILE:kirimasim-formal-native> 50 1)
  add_test(NAME native-instances COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/instances.py"
    $<TARGET_FILE:kirimasim-formal-native> 30 1)
  add_test(NAME native-long-bound COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/long_bound.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-long-random COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/random_diff.py"
    $<TARGET_FILE:kirimasim-formal-native> 60 44 40)
  add_test(NAME native-indexing COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/indexing.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-packed COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/packed.py"
    "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-arrays COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/arrays.py"
    "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-properties COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/properties.py"
    "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-unbounded COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/unbounded.py"
    "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-styles COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/styles.py"
    "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-clocks COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/clocks.py"
    "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-several-clocks COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/several_clocks.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-gated-clocks COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/gated_clocks.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-gate-styles COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/gate_styles.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-register-clocks COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/register_clocks.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-clock-muxes COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/clock_muxes.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-selected-clocks COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/selected_clocks.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-both-edges COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/both_edges.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-clock-periods COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/clock_periods.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-held-values COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/held_values.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-interfaces COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/interfaces.py"
    "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-top-interfaces COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/top_interfaces.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-scopes COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/scopes.py"
    "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-selections COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/selections.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-sequences COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/sequences.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-ranges COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/ranges.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-disable COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/disable.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-async-reset COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/async_reset.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-register-resets COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/register_resets.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-reset-functions COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/reset_functions.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-delays COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/delays.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-writers COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/writers.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-loops COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/loops.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-memories COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/memories.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-accesses COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/accesses.py"
    "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-reset-vectors COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/reset_vectors.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-large-memories COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/large_memories.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-assertions COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/assertions.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-moments COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/moments.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-comparisons COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/comparisons.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-skip COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/skip.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-assumptions COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/assumptions.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-free COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/free.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-fixed COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/fixed.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-undriven-bits COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/undriven_bits.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-unlabelled COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/unlabelled.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-mixed-drivers COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/mixed_drivers.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-combinational-checks COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/combinational_checks.py"
    "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-loop-parts COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/loop_parts.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-rtl-forms COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/rtl_forms.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-bit-cycles COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/bit_cycles.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-unread COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/unread.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-x-literals COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/x_literals.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-imported COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/imported.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-tristates COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/tristates.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-endings COMMAND "${Python3_EXECUTABLE}" -B
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/endings.py" "$<TARGET_FILE:kirimasim-formal-native>")
  add_test(NAME native-sampled COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/sampled.py"
    $<TARGET_FILE:kirimasim-formal-native> 25 11)
  add_test(NAME native-temporal COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/temporal.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-random-temporal COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/random_diff.py"
    $<TARGET_FILE:kirimasim-formal-native> 120 81 --temporal)
  add_test(NAME native-antecedents COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/antecedents.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-immediate COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/immediate.py"
    $<TARGET_FILE:kirimasim-formal-native> 40 1)
  add_test(NAME native-replay COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/replay.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-limits COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/limits.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-proof-recheck COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/proof_recheck.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-profile COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/search_profile.py"
    $<TARGET_FILE:kirimasim-formal-native>)
  add_test(NAME native-bench COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/bench.py"
    $<TARGET_FILE:kirimasim-formal-native> --quick)
  add_test(NAME native-build-config COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/build_config.py"
    "${CMAKE_COMMAND}" "${CMAKE_CURRENT_SOURCE_DIR}" "${CMAKE_GENERATOR}")
  set(KF_SHARED_TESTS "" CACHE PATH "Optional checkout of kirimasim-formal-tests")
  if(KF_SHARED_TESTS)
    add_test(NAME native-shared COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/shared.py"
      $<TARGET_FILE:kirimasim-formal-native> "${KF_SHARED_TESTS}")
    add_test(NAME native-shared-baseline COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/baseline.py"
      $<TARGET_FILE:kirimasim-formal-native> "${KF_SHARED_TESTS}")
    add_test(NAME native-shared-antecedents COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/antecedents.py"
      $<TARGET_FILE:kirimasim-formal-native> --shared "${KF_SHARED_TESTS}")
    add_test(NAME native-shared-k-induction COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/k_induction.py"
      $<TARGET_FILE:kirimasim-formal-native> --shared "${KF_SHARED_TESTS}")
    add_test(NAME native-k-machines COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/k_sweep.py"
      $<TARGET_FILE:kirimasim-formal-native> "${KF_SHARED_TESTS}")
    add_test(NAME native-k-history COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/k_sweep.py"
      $<TARGET_FILE:kirimasim-formal-native> "${KF_SHARED_TESTS}" --history 3)
    add_test(NAME native-machines COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/sweep_native.py"
      $<TARGET_FILE:kirimasim-formal-native> "${KF_SHARED_TESTS}")
    add_test(NAME native-packed-machines COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/sweep_native.py"
      $<TARGET_FILE:kirimasim-formal-native> "${KF_SHARED_TESTS}" --packed)
  endif()
endif()
