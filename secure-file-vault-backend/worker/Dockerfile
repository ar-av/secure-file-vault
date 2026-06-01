FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
# Update OS packages to pick up security fixes before installing Python deps
RUN apt-get update \
	&& apt-get upgrade -y \
	&& apt-get install -y --no-install-recommends ca-certificates \
	&& rm -rf /var/lib/apt/lists/* \
	&& python -m pip install --upgrade pip setuptools wheel \
	&& pip install --no-cache-dir -r requirements.txt

COPY . .

CMD ["python", "main.py"]