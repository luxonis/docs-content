#!/bin/bash

set -eux
args=("$@")

parser="$(pwd)/tools/analysis/docs_parser"

tmpdir=$(mktemp -d)
trap "rm -rf $tmpdir" EXIT

sudo apt-get update 

export OpenCV_DIR=/usr/local/share/opencv4

if [ "${args[0]}" = "v3_develop" ]; then
    sudo apt-get install -y \
        build-essential \
        ninja-build \
        cmake \
        pkg-config \
        python3-distutils \
        doxygen \
        graphviz \
        git \
        curl \
        zip \
        unzip \
        tar \
        libusb-1.0-0-dev \
        libudev-dev \
        libopencv-dev \
        libxi-dev \
        libxtst-dev \
        nasm \
        autoconf \
        automake \
        libtool \
        bison \
        libx11-dev \
        libxext-dev \
        libxrender-dev \
        libxrandr-dev \
        libxinerama-dev \
        libxcursor-dev \
        libcairo2-dev \
        libpango1.0-dev \
        libatk1.0-dev \
        libgdk-pixbuf2.0-dev
else
    sudo apt-get install -y \
        git \
        doxygen \
        build-essential \
        cmake \
        libusb-1.0-0-dev \
        libudev-dev \
        libopencv-dev
fi

pushd "$tmpdir"
git clone --branch ${args[0]} --depth 1 https://github.com/luxonis/depthai-core.git
cd depthai-core
git submodule update --init --recursive
cmake -S. -Bbuild -D'DEPTHAI_BUILD_DOCS=ON'
cmake --build build --target doxygen
cd build/docs
python3 "$parser"
cp ./api.json "${args[1]}/api.json"
popd
