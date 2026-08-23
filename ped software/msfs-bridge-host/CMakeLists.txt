cmake_minimum_required(VERSION 3.20)
project(fcp_bridge_host CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

if(NOT DEFINED MSFS_SDK)
    if(EXISTS "C:/MSFS 2024 SDK")
        set(MSFS_SDK "C:/MSFS 2024 SDK")
    elseif(EXISTS "C:/MSFS SDK")
        set(MSFS_SDK "C:/MSFS SDK")
    else()
        message(FATAL_ERROR "MSFS_SDK not found. Pass -DMSFS_SDK=...")
    endif()
endif()

add_executable(fcp-bridge-host src/main.cpp)
target_include_directories(fcp-bridge-host PRIVATE "${MSFS_SDK}/SimConnect SDK/include")
target_link_libraries(
    fcp-bridge-host
    PRIVATE
        "${MSFS_SDK}/SimConnect SDK/lib/SimConnect.lib"
        ws2_32
)
