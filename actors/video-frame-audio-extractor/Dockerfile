FROM apify/actor-python:3.12
USER root
# FFmpeg e ffprobe (LGPL/GPL) do repositório Debian
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/* \
 && ffmpeg -hide_banner -version | head -1 && ffprobe -hide_banner -version | head -1
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . ./
CMD ["python", "-m", "src"]
