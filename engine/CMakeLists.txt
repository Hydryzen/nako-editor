cmake_minimum_required(VERSION 3.20)
project(nako_engine LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT DEFINED FFMPEG_ROOT)
  set(FFMPEG_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/deps/ffmpeg")
endif()
if(NOT EXISTS "${FFMPEG_ROOT}/include/libswscale/swscale.h")
  message(FATAL_ERROR "FFmpeg no encontrado en ${FFMPEG_ROOT}")
endif()
set(FFMPEG_INCLUDE "${FFMPEG_ROOT}/include")
set(FFMPEG_LIBDIR  "${FFMPEG_ROOT}/lib")
set(FFMPEG_BINDIR  "${FFMPEG_ROOT}/bin")

add_library(engine SHARED
  src/engine.cpp
  src/ffmpeg_info.cpp
  src/audio.cpp
  src/video.cpp
)
target_include_directories(engine PRIVATE
  "${CMAKE_CURRENT_SOURCE_DIR}/include"
  "${CMAKE_CURRENT_SOURCE_DIR}/libraries"
  "${FFMPEG_INCLUDE}"
)
if(ANDROID)
  # FFmpeg propio con sufijo _nako: no choca con el que trae Qt Multimedia.
  foreach(lib avformat avcodec swresample swscale avutil)
    target_link_libraries(engine PRIVATE "${FFMPEG_LIBDIR}/lib${lib}_nako.so")
  endforeach()
  target_link_libraries(engine PRIVATE log m dl)
else()
  # Estrategia probada con este LLVM-MinGW: enlace estático del runtime C++.
  target_link_options(engine PRIVATE -static)
  target_link_libraries(engine PRIVATE
    "${FFMPEG_LIBDIR}/libavformat.dll.a"
    "${FFMPEG_LIBDIR}/libavcodec.dll.a"
    "${FFMPEG_LIBDIR}/libswresample.dll.a"
    "${FFMPEG_LIBDIR}/libswscale.dll.a"
    "${FFMPEG_LIBDIR}/libavutil.dll.a"
  )
endif()
set_target_properties(engine PROPERTIES
  OUTPUT_NAME "engine"
  RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/out"
  LIBRARY_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/out"
  ARCHIVE_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/out"
)
if(NOT ANDROID)
set_target_properties(engine PROPERTIES PREFIX "")
file(GLOB FFMPEG_DLLS
  "${FFMPEG_BINDIR}/avutil-*.dll"
  "${FFMPEG_BINDIR}/avformat-*.dll"
  "${FFMPEG_BINDIR}/avcodec-*.dll"
  "${FFMPEG_BINDIR}/swresample-*.dll"
  "${FFMPEG_BINDIR}/swscale-*.dll"
)
add_custom_command(TARGET engine POST_BUILD
  COMMAND ${CMAKE_COMMAND} -E copy_if_different ${FFMPEG_DLLS} "${CMAKE_CURRENT_SOURCE_DIR}/out/"
)
endif()
