# syntax=docker/dockerfile:1
# aifp/sbx-php83 (08 §C4, 10 E7.8): runs untrusted PHP project code (Laravel) inside a sandbox.
# Pinned by digest in the release manifest (12 §13); scanned with Trivy in CI.
FROM php:8.3-cli-bookworm

# tini is PID 1 through `docker run --init`; util-linux (setsid) and coreutils (timeout) give each
# exec its own process group and time limit; curl serves the runner's health probes. The
# extensions are the ones Laravel applications commonly need: PostgreSQL and MySQL drivers (the
# image already has SQLite), zip for Composer, intl, bcmath and pcntl.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        git curl unzip util-linux libpq-dev libzip-dev libicu-dev \
    && docker-php-ext-install -j"$(nproc)" pdo_pgsql pdo_mysql zip intl bcmath pcntl \
    && rm -rf /var/lib/apt/lists/*
COPY --from=composer:2.8 /usr/bin/composer /usr/local/bin/composer

# Composer and PHPUnit need more than the 128 MB default; nothing writes outside /workspace and
# /tmp (the root filesystem is read-only at run time). PHP's own server keeps compiled code
# between requests (opcache in the CLI) and checks every file for changes on each request, so
# an edited file is served at once.
RUN printf '%s\n' memory_limit=512M error_reporting=E_ALL display_errors=stderr \
        opcache.enable_cli=1 opcache.revalidate_freq=0 \
        > /usr/local/etc/php/conf.d/aifp.ini

# Never root (09 SC-28). /tmp is a tmpfs: Composer's home and cache live there.
RUN useradd --uid 10001 --user-group --create-home --shell /usr/sbin/nologin aif
USER 10001:10001
ENV HOME=/tmp/home \
    COMPOSER_HOME=/tmp/composer \
    COMPOSER_CACHE_DIR=/tmp/composer/cache \
    COMPOSER_NO_INTERACTION=1 \
    COMPOSER_ALLOW_SUPERUSER=0
WORKDIR /workspace
CMD ["sleep", "infinity"]
