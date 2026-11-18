# syntax=docker/dockerfile:1
# aifp/sbx-dotnet8 (08 §C4, 10 E7.8): runs untrusted .NET project code (ASP.NET Core) inside a
# sandbox. Pinned by digest in the release manifest (12 §13); scanned with Trivy in CI.
FROM mcr.microsoft.com/dotnet/sdk:8.0-bookworm-slim

# tini is PID 1 through `docker run --init`; util-linux (setsid) and coreutils (timeout) give each
# exec its own process group and time limit; curl serves the runner's health probes.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends curl util-linux \
    && rm -rf /var/lib/apt/lists/*

# Entity Framework Core's command-line tool, for `dotnet ef database update` (the migration gate).
# Installed at build time, outside any user's home: the root filesystem is read-only at run time.
RUN dotnet tool install dotnet-ef --version 8.0.11 --tool-path /opt/dotnet-tools \
    && chmod -R a+rX /opt/dotnet-tools

# Never root (09 SC-28). /tmp is a tmpfs: the CLI's home and the NuGet package cache live there.
# The user's home is /tmp/home in the user database too: the runtime keeps its named mutexes
# (NuGet's first-run step takes one) below the home it reads from there, not from $HOME, and
# the root filesystem is read-only at run time.
# MSBuild and the compiler server would otherwise outlive each command as background processes;
# a sandbox exec ends when its command ends. No telemetry, no first-run work, no dev certificate.
RUN useradd --uid 10001 --user-group --home-dir /tmp/home --no-create-home \
        --shell /usr/sbin/nologin aif
USER 10001:10001
ENV HOME=/tmp/home \
    DOTNET_CLI_HOME=/tmp/home \
    NUGET_PACKAGES=/tmp/nuget/packages \
    DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_NOLOGO=1 \
    DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1 \
    DOTNET_GENERATE_ASPNET_CERTIFICATE=false \
    DOTNET_CLI_USE_MSBUILD_SERVER=0 \
    MSBUILDDISABLENODEREUSE=1 \
    UseSharedCompilation=false \
    PATH=/opt/dotnet-tools:$PATH
WORKDIR /workspace
CMD ["sleep", "infinity"]
