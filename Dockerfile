FROM node:20-bookworm

# Python tools behind the conversions: pdf2docx and openpyxl (Word, Excel), python-pptx (PowerPoint),
# pikepdf (Protect and Unlock), PyMuPDF (PowerPoint, Edit Text and Redact).
# pdf2docx and python-docx stay on the versions faster_word.py was written for. To move on, run tests/test_faster_word.py first.
RUN apt-get update && \
    apt-get install -y \
      python3 \
      python3-pip \
      python3-dev \
      build-essential \
      libmupdf-dev \
      fonts-liberation \
      fonts-crosextra-carlito \
      fonts-crosextra-caladea \
      fonts-dejavu \
      fontconfig \
      --no-install-recommends && \
    pip3 install --break-system-packages pdf2docx==0.5.13 python-docx==1.2.0 pdfplumber openpyxl pikepdf pymupdf python-pptx && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY package.json .
RUN npm install --production
COPY server.js friendly-error.js limits.js .
COPY convert.py edit_engine.py faster_word.py in_sight.py table_cells.py tidy_excel.py tidy_word.py .
EXPOSE 3000
CMD ["node", "server.js"]
