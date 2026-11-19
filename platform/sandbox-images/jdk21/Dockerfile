# syntax=docker/dockerfile:1
# aifp/sbx-jdk21 (08 §C4, 10 E7.8, P5 slice 12): runs untrusted Java project code (Spring Boot with
# Maven) inside a sandbox. Pinned by digest in the release manifest (12 §13); scanned in CI.
FROM maven:3.9.9-eclipse-temurin-21

# tini is PID 1 through `docker run --init`; util-linux (setsid) and coreutils (timeout) give each
# exec its own process group and time limit; curl serves the runner's health probes.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends curl util-linux \
    && rm -rf /var/lib/apt/lists/*

# Maven reads no proxy from the environment. `mvn` here writes a settings file in /tmp (the root
# filesystem is read-only at run time) with the sandbox's HTTPS_PROXY, when an install gets one,
# and the local repository under /tmp, then runs Maven with it.
COPY mvn /usr/local/bin/mvn
RUN chmod 0755 /usr/local/bin/mvn

# Never root (09 SC-28). /tmp is a tmpfs: the home, Maven's repository and the JVM's files live
# there. A small heap and serial GC suit one-application sandboxes.
RUN useradd --uid 10001 --user-group --home-dir /tmp/home --no-create-home \
        --shell /usr/sbin/nologin aif
USER 10001:10001
ENV HOME=/tmp/home \
    MAVEN_CONFIG=/tmp/home/.m2 \
    JAVA_TOOL_OPTIONS="-XX:+UseSerialGC -Xss512k -XX:MaxRAMPercentage=50 -Djava.io.tmpdir=/tmp" \
    PATH=/usr/local/bin:$PATH
WORKDIR /workspace
CMD ["sleep", "infinity"]
