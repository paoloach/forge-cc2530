# GenericApp (Z-Stack 3.0, CC2530) - translated from CC2530DB/GenericApp.ewp
# for the portable icc8051 + xlink.
#
#   cmake -S . -B build -DCONFIG=CoordinatorEB     (or RouterEB, EndDeviceEB)
#   cmake --build build
#
# CMake does not know icc8051 as a C compiler, so the project uses LANGUAGES NONE
# and explicit custom commands.
cmake_minimum_required(VERSION 3.16)
project(GenericApp LANGUAGES NONE)

set(ZSTACK_ROOT "" CACHE PATH "Z-Stack SDK root")
if(NOT ZSTACK_ROOT)
  message(FATAL_ERROR "Pass -DZSTACK_ROOT=<path to Z-Stack 3.0.2>")
endif()
# The default is ../bin, which is where the three Rust tools are installed when they are
# built from this tree.  In this published copy bin/ is not populated (the release
# binaries are not tracked), so pass -DTOOLS_DIR=<dir with icc8051, a8051 and xlink> or
# rebuild the three projects (see README.md).
set(TOOLS_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../bin" CACHE PATH
  "icc8051/a8051/xlink directory (in this copy pass -DTOOLS_DIR=..., see README)")
find_program(ICC8051 icc8051 HINTS "${TOOLS_DIR}" NO_DEFAULT_PATH REQUIRED)
find_program(A8051 a8051 HINTS "${TOOLS_DIR}" NO_DEFAULT_PATH REQUIRED)
find_program(XLINK xlink HINTS "${TOOLS_DIR}" NO_DEFAULT_PATH REQUIRED)

# ---- runtime selection ----------------------------------------------------
# RUNTIME=free (default): the repository runtime/ replaces the whole IAR 8051 tree
#   (headers, banked call support and the CLib library).  runtime/lib/clib-pli-blxd.r51
#   is a build artefact produced by runtime/build.sh and is not tracked by git, so it
#   must exist before configuring.
# RUNTIME=iar: use a local IAR installation for comparisons.  IAR_HOME is then the root
#   of that installation (the directory that contains inc/, src/lib/ and lib/clib/);
#   its default is <repo>/../8051 and it is not used at all with RUNTIME=free.
set(RUNTIME "free" CACHE STRING "Runtime: free (repository runtime/, no IAR) or iar (local IAR install)")
set_property(CACHE RUNTIME PROPERTY STRINGS free iar)
set(IAR_HOME "" CACHE PATH
  "IAR 8051 installation root (default: <repo>/../8051; only used with RUNTIME=iar)")

if(RUNTIME STREQUAL "free")
  set(RUNTIME_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../runtime")
  set(IAR_INC "${RUNTIME_DIR}/inc")
  set(RUNTIME_LIB "${RUNTIME_DIR}/lib/clib-pli-blxd.r51")
  set(BANKED_SOURCE "${RUNTIME_DIR}/src/banked_cc2530.s51")
  # banked_cc2530.s51 exports the un-suffixed ?BCALL/?BRET/?BDISPATCH names and the
  # compiler/Z-Stack code refers to those, so the IAR -e aliases are not needed.  Our
  # xlink reads -e NEW=OLD as "references to OLD resolve to NEW", so keeping them here
  # would redirect the references to the undefined _FF names.
  set(LINK_ALIASES "")
  if(NOT EXISTS "${RUNTIME_LIB}")
    message(FATAL_ERROR
      "Free runtime library not found: ${RUNTIME_LIB}\n"
      "It is a build artefact (gitignored). Run runtime/build.sh first, or pass "
      "-DRUNTIME=iar -DIAR_HOME=<IAR 8051 installation>.")
  endif()
  if(NOT EXISTS "${BANKED_SOURCE}")
    message(FATAL_ERROR "Free runtime banked support source not found: ${BANKED_SOURCE}")
  endif()
elseif(RUNTIME STREQUAL "iar")
  if(NOT IAR_HOME)
    set(IAR_HOME "${CMAKE_CURRENT_SOURCE_DIR}/../8051")
  endif()
  get_filename_component(IAR_HOME "${IAR_HOME}" ABSOLUTE)
  set(IAR_INC "${IAR_HOME}/inc")
  set(RUNTIME_LIB "${IAR_HOME}/lib/clib/cl-pli-blxd-1e16x01.r51")
  set(BANKED_SOURCE "${IAR_HOME}/src/lib/iar_banked_code_support.s51")
  # Accepted by the IAR linker as well; needed when the support module exports the
  # _FF names instead of the un-suffixed ones.
  set(LINK_ALIASES -e?BCALL_FF=?BCALL -e?BRET_FF=?BRET -e?BDISPATCH_FF=?BDISPATCH)
  if(NOT EXISTS "${IAR_INC}" OR NOT EXISTS "${RUNTIME_LIB}" OR NOT EXISTS "${BANKED_SOURCE}")
    message(FATAL_ERROR
      "IAR installation incomplete under IAR_HOME=${IAR_HOME}: expected inc/, "
      "${RUNTIME_LIB} and ${BANKED_SOURCE}.")
  endif()
else()
  message(FATAL_ERROR "Unknown RUNTIME '${RUNTIME}'; use free or iar")
endif()

set(CONFIG "CoordinatorEB" CACHE STRING "IAR configuration")
set_property(CACHE CONFIG PROPERTY STRINGS CoordinatorEB RouterEB EndDeviceEB)

# Values of the IAR project (banked code, large data, xdata reentrant).
set(CODE_MODEL banked CACHE STRING "--code_model")
set(DATA_MODEL large CACHE STRING "--data_model")
set(CALLING_CONVENTION xdata_reentrant CACHE STRING "--calling_convention")
option(CDB_SMOKE "Emit limited CDB for the unoptimized osalInitTasks unit" OFF)
option(CDB_FULL "With CDB_SMOKE: emit functions, globals and best-effort lines for ALL modules (code unchanged)" OFF)

get_filename_component(ROOT "${ZSTACK_ROOT}" ABSOLUTE)
set(PRJ "${ROOT}/Projects/zstack")
set(APP "${PRJ}/HomeAutomation/GenericApp")
set(C "${ROOT}/Components")
set(CFG_DIR "${PRJ}/Tools/CC2530DB")

# ---- per-configuration settings -------------------------------------------
set(PRO_LIB Router-Pro)
set(EXTRA_DEFINES "")
if(CONFIG STREQUAL "CoordinatorEB")
  set(ROLE_CFG f8wCoord.cfg)
elseif(CONFIG STREQUAL "RouterEB")
  set(ROLE_CFG f8wRouter.cfg)
elseif(CONFIG STREQUAL "EndDeviceEB")
  set(ROLE_CFG f8wEndev.cfg)
  set(PRO_LIB EndDevice-Pro)
  set(EXTRA_DEFINES xPOWER_SAVING NWK_AUTO_POLL)
else()
  message(FATAL_ERROR "Unknown CONFIG '${CONFIG}'")
endif()

set(DEFINES
  SECURE=1 TC_LINKKEY_JOIN NV_INIT NV_RESTORE ${EXTRA_DEFINES}
  xZTOOL_P1 xMT_TASK xMT_APP_FUNC xMT_SYS_FUNC xMT_ZDO_FUNC xMT_ZDO_MGMT
  xMT_APP_CNF_FUNC LEGACY_LCD_DEBUG LCD_SUPPORTED=DEBUG MULTICAST_ENABLED=FALSE
  ZCL_READ ZCL_WRITE ZCL_BASIC ZCL_IDENTIFY ZCL_SCENES ZCL_GROUPS)

# ---- include paths --------------------------------------------------------
set(INCLUDES
  ${APP}/CC2530DB ${APP}/Source ${PRJ}/HomeAutomation/Source
  ${PRJ}/ZMain/TI2530DB
  ${C}/hal/include ${C}/hal/target/CC2530EB
  ${C}/mac/include ${C}/mac/high_level ${C}/mac/low_level/srf04
  ${C}/mac/low_level/srf04/single_chip
  ${C}/mt ${C}/osal/include ${C}/services/saddr ${C}/services/sdata
  ${C}/stack/af ${C}/stack/bdb ${C}/stack/GP ${C}/stack/nwk ${C}/stack/sapi
  ${C}/stack/sec ${C}/stack/sys ${C}/stack/zcl ${C}/stack/zdo
  ${C}/zmac ${C}/zmac/f8w
  ${IAR_INC} ${IAR_INC}/clib)   # replaces $TOOLKIT_DIR$\inc

# ---- sources --------------------------------------------------------------
function(add_sources dir)
  foreach(f ${ARGN})
    list(APPEND SOURCES "${dir}/${f}")
  endforeach()
  set(SOURCES "${SOURCES}" PARENT_SCOPE)
endfunction()

set(SOURCES "")
add_sources(${APP}/Source OSAL_GenericApp.c zcl_genericapp.c zcl_genericapp_data.c)
add_sources(${C}/stack/bdb bdb.c bdb_FindingAndBinding.c bdb_Reporting.c
  bdb_tlCommissioning.c bdb_touchlink.c bdb_touchlink_initiator.c bdb_touchlink_target.c)
add_sources(${C}/stack/GP gp_common.c gp_proxyTbl.c)
add_sources(${C}/hal/common hal_assert.c hal_drivers.c)
add_sources(${C}/hal/target/CC2530EB hal_adc.c hal_dma.c hal_flash.c hal_key.c
  hal_lcd.c hal_led.c hal_sleep.c hal_startup.c hal_timer.c hal_uart.c)
add_sources(${C}/mac/high_level mac_cfg.c mac_pib.c)
add_sources(${C}/mac/low_level/srf04 mac_autopend.c mac_backoff_timer.c
  mac_low_level.c mac_radio.c mac_rx.c mac_rx_onoff.c mac_sleep.c mac_tx.c)
add_sources(${C}/mac/low_level/srf04/single_chip mac_csp_tx.c mac_mcu.c mac_mem.c
  mac_radio_defs.c mac_rffrontend.c)
add_sources(${C}/mt DebugTrace.c MT.c MT_AF.c MT_APP.c MT_APP_CONFIG.c MT_DEBUG.c
  MT_GP.c MT_NWK.c MT_SAPI.c MT_SYS.c MT_TASK.c MT_UART.c MT_UTIL.c MT_VERSION.c MT_ZDO.c)
add_sources(${C}/stack/nwk BindingTable.c nwk_globals.c stub_aps.c)
add_sources(${C}/stack/sys ZDiags.c ZGlobals.c)
add_sources(${C}/osal/common OSAL.c OSAL_Clock.c OSAL_Memory.c OSAL_PwrMgr.c OSAL_Timers.c)
add_sources(${C}/osal/mcu/cc2530 OSAL_Nv.c)
add_sources(${C}/stack/af AF.c)
add_sources(${C}/stack/zcl zcl.c zcl_diagnostic.c zcl_general.c zcl_green_power.c)
add_sources(${PRJ}/HomeAutomation/Source zcl_ha.c)
add_sources(${C}/services/saddr saddr.c)
add_sources(${C}/stack/zdo ZDApp.c ZDConfig.c ZDNwkMgr.c ZDObject.c ZDProfile.c ZDSecMgr.c)
add_sources(${C}/zmac/f8w zmac.c zmac_cb.c)
add_sources(${PRJ}/ZMain/TI2530DB OnBoard.c ZMain.c)

# Assembler sources: assembled with a8051.  chipcon_cstartup.s51 (from Z-Stack) provides
# CSTARTUP and VIRTUAL_REGISTERS; BANKED_SOURCE provides the banked call helpers.
set(ASM_SOURCES
  ${C}/osal/mcu/cc2530/OSAL_Math.s51
  ${PRJ}/ZMain/TI2530DB/chipcon_cstartup.s51
  ${BANKED_SOURCE})

# ---- compiler option file -------------------------------------------------
# The portable icc8051 does not understand comments inside -f files, so the
# -D lines of the f8w*.cfg files are extracted here.
set(OPTS "")
foreach(cfg ${ROLE_CFG} f8wConfig.cfg f8wZCL.cfg)
  set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS ${CFG_DIR}/${cfg})
  file(STRINGS ${CFG_DIR}/${cfg} lines REGEX "^-D")
  foreach(l IN LISTS lines)
    string(REGEX REPLACE "[ \t]*//.*$" "" l "${l}")
    string(STRIP "${l}" l)
    string(APPEND OPTS "${l}\n")
  endforeach()
endforeach()
foreach(d ${DEFINES})
  string(APPEND OPTS "-D${d}\n")
endforeach()
foreach(i ${INCLUDES})
  string(APPEND OPTS "-I\"${i}\"\n")
endforeach()
set(OPT_FILE ${CMAKE_BINARY_DIR}/icc8051.opts)
file(CONFIGURE OUTPUT ${OPT_FILE} CONTENT "${OPTS}" @ONLY)

# No dependency scanning: any header change rebuilds everything.
set(HEADERS "")
foreach(i ${INCLUDES})
  file(GLOB h CONFIGURE_DEPENDS ${i}/*.h)
  list(APPEND HEADERS ${h})
endforeach()

# ---- compile --------------------------------------------------------------
set(OBJECTS "")
file(MAKE_DIRECTORY ${CMAKE_BINARY_DIR}/obj ${CMAKE_BINARY_DIR}/list)
foreach(src ${SOURCES})
  get_filename_component(name ${src} NAME_WE)
  set(obj ${CMAKE_BINARY_DIR}/obj/${name}.r51)
  set(DEBUG_FLAGS -Ohz --debug)
  if(CDB_SMOKE)
    # Keep the rest of the firmware optimized and outside the narrow CDB
    # subset. OSAL_GenericApp.c contains one void(void) function.
    if(name STREQUAL "OSAL_GenericApp")
      set(DEBUG_FLAGS -On --debug)
    elseif(CDB_FULL)
      set(DEBUG_FLAGS -Ohz --debug)
    elseif(name STREQUAL "zcl_genericapp" OR name STREQUAL "zcl_genericapp_data")
      set(DEBUG_FLAGS -Ohz --debug-globals-only)
    else()
      set(DEBUG_FLAGS -Ohz)
    endif()
  endif()
  add_custom_command(OUTPUT ${obj}
    COMMAND ${ICC8051} ${src} --silent -f ${OPT_FILE}
            --code_model ${CODE_MODEL} --data_model ${DATA_MODEL}
            --calling_convention ${CALLING_CONVENTION}
            --core=plain --dptr=16,1 --place_constants=data_rom --nr_virtual_regs 16 ${DEBUG_FLAGS} -e
            -o ${obj}
    DEPENDS ${src} ${OPT_FILE} ${HEADERS} ${ICC8051}
    COMMENT "icc8051 ${name}.c"
    VERBATIM)
  list(APPEND OBJECTS ${obj})
endforeach()

# The assembler sources include iar_common.h (and banked_cc2530.s51 also needs the
# runtime headers), so the toolchain include root is always passed explicitly.
set(ASM_INCLUDES ${INCLUDES} ${IAR_INC})
list(REMOVE_DUPLICATES ASM_INCLUDES)
set(ASM_OBJECTS "")
set(ASM_INC_ARGS "")
foreach(i ${ASM_INCLUDES})
  list(APPEND ASM_INC_ARGS "-I${i}")
endforeach()
foreach(src ${ASM_SOURCES})
  get_filename_component(name ${src} NAME_WE)
  set(obj ${CMAKE_BINARY_DIR}/obj/${name}.r51)
  add_custom_command(OUTPUT ${obj}
    COMMAND ${A8051} ${src} -S -D__CORE__=1 -D__CODE_MODEL__=2 -D__DATA_MODEL__=2 -D__CALLING_CONVENTION__=4 -D__NUMBER_OF_DPTRS__=1 ${ASM_INC_ARGS} -o ${obj}
    DEPENDS ${src} ${A8051}
    COMMENT "a8051 ${name}.s51"
    VERBATIM)
  list(APPEND ASM_OBJECTS ${obj})
endforeach()

# ---- link -----------------------------------------------------------------
# Numbers are hexadecimal. The values come from the "General" page of the IAR
# project, which IAR passes to XLINK implicitly.
set(NR_OF_BANKS 7 CACHE STRING "hex, 7 = CC2530F256")
# LINK_ALIASES is the IAR -e set (empty with the free runtime, see the runtime
# selection above).
set(LINK_DEFS
  -D_IDATA_STACK_SIZE=C0 -D_PDATA_STACK_SIZE=80 -D_XDATA_STACK_SIZE=400
  -D_EXTENDED_STACK_SIZE=3FF -D_EXTENDED_STACK_START=0
  -D_NR_OF_BANKS=${NR_OF_BANKS} -D_CODEBANK_START=8000 -D_CODEBANK_END=FFFF
  -D?CBANK=9F -D?CBANK_MASK=FF
  ${LINK_ALIASES})
# TI binary (UBROF) libraries and the selected runtime library (free CLib replacement
# or the IAR CLib).
set(LIBS
  ${PRJ}/Libraries/TI2530DB/bin/${PRO_LIB}.lib
  ${PRJ}/Libraries/TI2530DB/bin/Security.lib
  ${PRJ}/Libraries/TIMAC/bin/TIMAC-CC2530.lib
  ${RUNTIME_LIB})
set(LIB_ARGS "")
foreach(l ${LIBS})
  list(APPEND LIB_ARGS -C ${l})
endforeach()

set(HEX ${CMAKE_BINARY_DIR}/GenericApp.hex)
set(CDB_ARGS "")
set(LINK_OUTPUTS ${HEX})
set(CDB_COPY_COMMAND "")
if(CDB_SMOKE)
  list(APPEND CDB_ARGS --cdb ${CMAKE_BINARY_DIR}/GenericApp.cdb)
  list(APPEND LINK_OUTPUTS ${CMAKE_BINARY_DIR}/GenericApp.cdb ${CMAKE_BINARY_DIR}/GenericApp.ihx)
  set(CDB_COPY_COMMAND COMMAND ${CMAKE_COMMAND} -E copy_if_different ${HEX} ${CMAKE_BINARY_DIR}/GenericApp.ihx)
endif()
add_custom_command(OUTPUT ${LINK_OUTPUTS}
  COMMAND ${XLINK} ${LINK_DEFS} -f ${CFG_DIR}/f8w2530.xcl
          ${OBJECTS} ${ASM_OBJECTS} ${LIB_ARGS}
          -xsme -l ${CMAKE_BINARY_DIR}/list/GenericApp.map
          -Fintel-extended -o ${HEX} ${CDB_ARGS}
  ${CDB_COPY_COMMAND}
  DEPENDS ${OBJECTS} ${ASM_OBJECTS} ${CFG_DIR}/f8w2530.xcl ${RUNTIME_LIB} ${XLINK}
  COMMENT "xlink GenericApp.hex"
  VERBATIM)
add_custom_target(GenericApp ALL DEPENDS ${LINK_OUTPUTS})

# ---- tests ----------------------------------------------------------------
# The free-runtime tests configure and build all three roles in fresh isolated
# trees using the tool and SDK paths of this build.  The child builds disable
# BUILD_TESTING, so CTest is never re-entered.  Map provenance is checked from
# the real FILE NAME records only; see tests/check_map_provenance.py.
include(CTest)
if(BUILD_TESTING)
  find_package(Python3 COMPONENTS Interpreter QUIET)
  if(NOT Python3_Interpreter_FOUND)
    message(WARNING "Python 3 not found: GenericApp CTest coverage is disabled")
  else()
    list(LENGTH SOURCES APP_SOURCE_COUNT)
    list(LENGTH ASM_SOURCES ASM_SOURCE_COUNT)
    math(EXPR EXPECTED_OBJECTS "${APP_SOURCE_COUNT} + ${ASM_SOURCE_COUNT}")

    if(RUNTIME STREQUAL "free")
      foreach(test_cfg CoordinatorEB RouterEB EndDeviceEB)
        if(test_cfg STREQUAL "EndDeviceEB")
          set(TEST_PRO_LIB EndDevice-Pro.lib)
        else()
          set(TEST_PRO_LIB Router-Pro.lib)
        endif()
        set(TEST_REQ_ARGS
          --require-lib Security.lib
          --require-lib TIMAC-CC2530.lib
          --require-lib ${TEST_PRO_LIB})
        set(TEST_CDB_ARGS "")
        if(CDB_SMOKE)
          set(TEST_CDB_ARGS --cdb-smoke)
        endif()
        add_test(NAME genericapp_free_${test_cfg}
          COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/run_free_build.py
            --cmake ${CMAKE_COMMAND}
            --source-dir ${CMAKE_CURRENT_SOURCE_DIR}
            --work-dir ${CMAKE_CURRENT_BINARY_DIR}/ctest/${test_cfg}
            --config ${test_cfg}
            --zstack-root ${ROOT}
            --icc8051 ${ICC8051}
            --a8051 ${A8051}
            --xlink ${XLINK}
            --runtime-lib ${RUNTIME_LIB}
            --expect-app-objects ${EXPECTED_OBJECTS}
            ${TEST_CDB_ARGS}
            ${TEST_REQ_ARGS})
        set_tests_properties(genericapp_free_${test_cfg} PROPERTIES
          RUN_SERIAL TRUE TIMEOUT 1800)
      endforeach()
    endif()

    add_test(NAME genericapp_map_provenance_policy
      COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_map_policy.py)
  endif()
endif()
