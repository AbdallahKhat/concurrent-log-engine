cmake_minimum_required(VERSION 3.16)

project(ConcurrentLogEngine VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

find_package(Threads REQUIRED)

option(ENABLE_ASAN "Enable AddressSanitizer and UndefinedBehaviourSanitizer" OFF)
option(ENABLE_TSAN "Enable ThreadSanitizer" OFF)

if(ENABLE_ASAN AND ENABLE_TSAN)
    message(FATAL_ERROR "ENABLE_ASAN and ENABLE_TSAN cannot be enabled at the same time.")
endif()

add_library(sanitizer_flags INTERFACE)

if(ENABLE_ASAN)
    target_compile_options(sanitizer_flags INTERFACE
        -fsanitize=address,undefined
        -fno-sanitize-recover=all  # Abort with non-zero exit on UBSan errors so pytest catches them
        -fno-omit-frame-pointer
        -g
        -O1
    )
    target_link_options(sanitizer_flags INTERFACE
        -fsanitize=address,undefined
    )
elseif(ENABLE_TSAN)
    target_compile_options(sanitizer_flags INTERFACE
        -fsanitize=thread
        -fno-omit-frame-pointer
        -g
        -O1
    )
    target_link_options(sanitizer_flags INTERFACE
        -fsanitize=thread
    )
endif()

add_library(concurrency_utils STATIC
    src/cli_parser.cpp
    src/log_reader.cpp
    src/log_analyzer.cpp
    src/log_writer.cpp
    src/log_ipc_sender.cpp
    src/log_ipc_receiver.cpp
)

target_include_directories(concurrency_utils PUBLIC include)

target_link_libraries(concurrency_utils
    PUBLIC
    Threads::Threads
    sanitizer_flags
)

add_executable(log_processor_daemon src/processor_main.cpp)

target_link_libraries(log_processor_daemon PRIVATE concurrency_utils)

add_executable(log_sink_daemon src/sink_main.cpp)

target_link_libraries(log_sink_daemon PRIVATE concurrency_utils)
