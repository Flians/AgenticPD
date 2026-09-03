# AgenticPD + OpenROAD-flow-scripts in one image.
#
#   git clone --recurse-submodules <repo> && cd AgenticPD   # recursive: ORFS
#   docker build -t agenticpd .                               # nests its tools
#   docker run -e DASHSCOPE_API_KEY -it agenticpd \
#       python3 scripts/run_tree.py gcd ./designs/sky130hd/gcd/config.mk \
#           gcd_sky130hd_tree_s1
#
# The ORFS build step compiles OpenROAD/yosys from the pinned submodule and
# takes a while (~1 h, needs >=8 GB RAM). See versions.lock for the pin.

# Ubuntu 24.04 ships Python 3.12 (the agent stack needs >= 3.11) and is a
# supported ORFS dependency-installer target.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        sudo git time python3 python3-pip python3-venv ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /AgenticPD
COPY third_party/OpenROAD-flow-scripts third_party/OpenROAD-flow-scripts

# ORFS's own dependency installer + build (compiles OpenROAD and yosys).
# The submodule tree is COPYed without its git metadata, so the ORFS helper
# steps that touch git (setup.sh's submodule check, build_openroad.sh's
# submodule init) are bypassed: --no_init builds from the checked-out tree,
# which therefore must already contain ORFS's nested tool submodules
# (tools/OpenROAD, tools/yosys, ...): clone with --recurse-submodules or run
# `git submodule update --init --recursive` before `docker build`.
RUN cd third_party/OpenROAD-flow-scripts \
    && ./etc/DependencyInstaller.sh -base \
    && ./etc/DependencyInstaller.sh -common -prefix="$(pwd)/dependencies"
RUN cd third_party/OpenROAD-flow-scripts && ./build_openroad.sh --local --no_init

COPY pyproject.toml README.md LICENSE versions.lock ./
COPY src src
COPY scripts scripts
COPY tests tests
RUN pip3 install --no-cache-dir --break-system-packages -e .

CMD ["python3", "scripts/check_setup.py"]
