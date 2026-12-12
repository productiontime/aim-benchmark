cmake_minimum_required(VERSION 3.22)
project(BenchHost VERSION 0.1.0 LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
set(JUCE_DIR "" CACHE PATH "Path to a JUCE 8 source checkout")
if(NOT EXISTS "${JUCE_DIR}/CMakeLists.txt")
    message(FATAL_ERROR "Set JUCE_DIR to a JUCE 8 source checkout")
endif()
add_subdirectory("${JUCE_DIR}" juce EXCLUDE_FROM_ALL)

juce_add_console_app(BenchHost PRODUCT_NAME "BenchHost")
target_sources(BenchHost PRIVATE main.cpp)
target_compile_definitions(BenchHost PRIVATE
    JUCE_WEB_BROWSER=0
    JUCE_USE_CURL=0
    JUCE_PLUGINHOST_VST3=1
    JUCE_PLUGINHOST_AU=$<BOOL:${APPLE}>
)
target_link_libraries(BenchHost PRIVATE
    juce::juce_audio_utils
    juce::juce_audio_processors
    juce::juce_recommended_config_flags
)

add_library(benchblocks SHARED ../blocks/blocks_c.cpp)
set_target_properties(benchblocks PROPERTIES WINDOWS_EXPORT_ALL_SYMBOLS ON)
install(TARGETS BenchHost benchblocks RUNTIME DESTINATION bin LIBRARY DESTINATION bin)
