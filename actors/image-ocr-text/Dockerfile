FROM apify/actor-python:3.12
USER root
# Tesseract OCR (Apache 2.0) com modelos rápidos de 20 idiomas, do repositório Debian
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr \
    tesseract-ocr-eng tesseract-ocr-por tesseract-ocr-spa tesseract-ocr-fra tesseract-ocr-deu \
    tesseract-ocr-ita tesseract-ocr-nld tesseract-ocr-pol tesseract-ocr-tur tesseract-ocr-rus \
    tesseract-ocr-ukr tesseract-ocr-ind tesseract-ocr-vie tesseract-ocr-ara tesseract-ocr-hin \
    tesseract-ocr-chi-sim tesseract-ocr-chi-tra tesseract-ocr-jpn tesseract-ocr-kor tesseract-ocr-tha \
 && rm -rf /var/lib/apt/lists/* \
 && tesseract --list-langs
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . ./
CMD ["python", "-m", "src"]
