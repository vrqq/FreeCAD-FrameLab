cmake_minimum_required(VERSION 3.26)
project(SlvSketchABI LANGUAGES CXX)

# The FreeCAD.app runtime omits headers. Use ordinary CPython development
# headers and its limited ABI, without linking the build host's interpreter.
find_package(Python3 3.11 REQUIRED COMPONENTS Development.SABIModule)
set(SLVS_ROOT "" CACHE PATH "Source tree containing include/slvs.h and build/bin")
find_path(SLVS_INCLUDE_DIR slvs.h HINTS "${SLVS_ROOT}/include" REQUIRED)
find_library(SLVS_LIBRARY slvs HINTS "${SLVS_ROOT}/build/bin" REQUIRED)
if(SLVS_LIBRARY MATCHES "\\.a$")
    message(FATAL_ERROR "SLVS_LIBRARY must point to the shared library")
endif()

Python3_add_library(_slvs_abi MODULE USE_SABI 3.11 WITH_SOABI slvs_abi.cpp)
target_compile_features(_slvs_abi PRIVATE cxx_std_17)
target_include_directories(_slvs_abi PRIVATE "${SLVS_INCLUDE_DIR}")
target_link_libraries(_slvs_abi PRIVATE "${SLVS_LIBRARY}")
get_filename_component(slvs_dir "${SLVS_LIBRARY}" DIRECTORY)
set_target_properties(_slvs_abi PROPERTIES BUILD_RPATH "${slvs_dir}")

set(FREECAD_RESOURCES "" CACHE PATH "FreeCAD runtime containing bin/python and lib/FreeCAD.so")
if(FREECAD_RESOURCES)
    if(NOT EXISTS "${FREECAD_RESOURCES}/bin/python" OR NOT EXISTS "${FREECAD_RESOURCES}/lib/FreeCAD.so")
        message(FATAL_ERROR "Expected the FreeCAD.app Contents/Resources directory")
    endif()
    enable_testing()
    get_filename_component(repo "${CMAKE_CURRENT_SOURCE_DIR}/../../.." ABSOLUTE)
    add_test(NAME slvsketch_native
        COMMAND "${CMAKE_COMMAND}" -E env
            "SLVS_LIBRARY=${SLVS_LIBRARY}"
            "FREECAD_USER_HOME=${CMAKE_CURRENT_BINARY_DIR}/test-home"
            "PYTHONPATH=$<TARGET_FILE_DIR:_slvs_abi>:${repo}:${FREECAD_RESOURCES}/lib"
            "${FREECAD_RESOURCES}/bin/python" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/../dev/test_native.py" -v)
    file(MAKE_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/test-home")
    if(EXISTS "${FREECAD_RESOURCES}/bin/freecadcmd")
        add_test(NAME slvsketch_freecadcmd
            COMMAND "${CMAKE_COMMAND}" -E env
                "SLVS_LIBRARY=${SLVS_LIBRARY}"
                "FREECAD_USER_HOME=${CMAKE_CURRENT_BINARY_DIR}/cmd-home"
                "${FREECAD_RESOURCES}/bin/freecadcmd"
                -P "${repo}" -P "$<TARGET_FILE_DIR:_slvs_abi>"
                "${CMAKE_CURRENT_SOURCE_DIR}/check_load.py")
        file(MAKE_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/cmd-home")
        # freecadcmd can process a failed Python file and still return zero.
        set_tests_properties(slvsketch_freecadcmd PROPERTIES
            PASS_REGULAR_EXPRESSION "SlvSketch native ABI verified")
    endif()
endif()

set_target_properties(_slvs_abi PROPERTIES INSTALL_RPATH "${slvs_dir}")
install(TARGETS _slvs_abi LIBRARY DESTINATION freecad/slvsketch/native)
