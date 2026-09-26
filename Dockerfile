ARG MICROMAMBA_VERSION=2.8.1
FROM mambaorg/micromamba:${MICROMAMBA_VERSION}

COPY --chown=$MAMBA_USER:$MAMBA_USER environment.yml /tmp/autogmx-environment.yml
RUN micromamba install -y -n base -f /tmp/autogmx-environment.yml && \
    micromamba clean --all --yes

WORKDIR /opt/autogmx
COPY --chown=$MAMBA_USER:$MAMBA_USER . /opt/autogmx
ARG MAMBA_DOCKERFILE_ACTIVATE=1
RUN python -m pip install --no-deps -e /opt/autogmx

VOLUME ["/work/input", "/work/projects", "/work/cache"]
WORKDIR /work/projects
ENTRYPOINT ["python", "-m", "app.cli"]
CMD ["--help"]
