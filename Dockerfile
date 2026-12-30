FROM python:3.14-slim-bookworm

WORKDIR /bot

COPY pyproject.toml .

RUN pip3 install --no-cache-dir . && \
    rm -f pyproject.toml

COPY bot .

RUN useradd -m user && \
    chown -R user:user .

USER user

ENTRYPOINT ["python3", "-u", "main.py"]
