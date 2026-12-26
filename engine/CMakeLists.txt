cmake_minimum_required(VERSION 3.20)
project(nako_engine LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT DEFINED FFMPEG_ROOT)
  message(FATAL_ERROR "FFMPEG_ROOT no definido")
endif()
set(FFMPEG_INCLUDE "${FFMPEG_ROOT}/include")
set(FFMPEG_LIBDIR  "${FFMPEG_ROOT}/lib")
set(FFMPEG_BINDIR  "${FFMPEG_ROOT}/bin")

add_library(engine SHARED
  src/engine.cpp
  src/ffmpeg_info.cpp
  src/audio.cpp
)
target_include_directories(engine PRIVATE
  "${CMAKE_CURRENT_SOURCE_DIR}/include"
  "${CMAKE_CURRENT_SOURCE_DIR}/libraries"
  "${FFMPEG_INCLUDE}"
)
# Estrategia probada con este LLVM-MinGW: enlace estático del runtime C++.
target_link_options(engine PRIVATE -static)
# Solo avutil tiene justificación en esta etapa (av_version_info en ffmpeg_info.cpp).
target_link_libraries(engine PRIVATE
  "${FFMPEG_LIBDIR}/libavformat.dll.a"
  "${FFMPEG_LIBDIR}/libavcodec.dll.a"
  "${FFMPEG_LIBDIR}/libswresample.dll.a"
  "${FFMPEG_LIBDIR}/libavutil.dll.a"
)
set_target_properties(engine PROPERTIES
  PREFIX ""
  OUTPUT_NAME "engine"
  RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/out"
  LIBRARY_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/out"
  ARCHIVE_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/out"
)
add_custom_command(TARGET engine POST_BUILD
  COMMAND ${CMAKE_COMMAND} -E copy_if_different
    "${FFMPEG_BINDIR}/avutil-61.dll" "${CMAKE_CURRENT_SOURCE_DIR}/out/"
)

