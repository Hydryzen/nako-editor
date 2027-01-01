# Enlace del engine para Android; lo incluye engine/CMakeLists.txt.
# FFmpeg propio con sufijo _nako: no choca con el que trae Qt Multimedia.
foreach(lib avformat avcodec swresample swscale avutil)
  target_link_libraries(engine PRIVATE "${FFMPEG_LIBDIR}/lib${lib}_nako.so")
endforeach()
target_link_libraries(engine PRIVATE log m dl)
set_target_properties(engine PROPERTIES
  OUTPUT_NAME "engine"
  LIBRARY_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/out"
)
