# From the repository root:
#   docker build -f paper/artifact/Dockerfile -t rattle-ifc-artifact .
#   docker run --rm --network=none rattle-ifc-artifact
#
# The default image holds the release binaries, the sources and the scripts. It runs the quick
# checks. The "proofs" stage adds Bazel and the pinned Rattle tools for the full reproduction:
#   docker build -f paper/artifact/Dockerfile --target proofs -t rattle-ifc-proofs .
#   docker run --rm -it rattle-ifc-proofs ./paper/artifact/reproduce.sh --proofs
FROM ubuntu:24.04@sha256:2cdbdced2e493da98397988c0b9d4da21e8d4e4294a9bda51ee17d2df95e246a AS quick
RUN apt-get update \
    && apt-get install -y --no-install-recommends git python3 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /artifact
COPY . .
RUN git config --global --add safe.directory /artifact
CMD ["./paper/artifact/reproduce.sh"]

FROM quick AS proofs
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl gcc g++ make binutils zip unzip xz-utils \
    && rm -rf /var/lib/apt/lists/*
# Bazelisk reads .bazelversion (9.3.1) and fetches that release of Bazel on first use.
RUN curl --proto '=https' -fsSL -o /usr/local/bin/bazelisk \
        https://github.com/bazelbuild/bazelisk/releases/download/v1.31.0/bazelisk-linux-amd64 \
    && echo '37c6c243a5a0d2cb6a16a74012c108c47ae9eb5c0455251881e66e7f393a4ce1  /usr/local/bin/bazelisk' | sha256sum --check \
    && chmod 755 /usr/local/bin/bazelisk
# setup.sh pins the Rattle sources and a community compiler build by SHA-256. A host link is replaced.
RUN rm -rf .rattle bazel-* && ./scripts/setup.sh

FROM quick
