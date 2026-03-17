# 🪪 Business Card OCR Service

A light-weight and efficient business card information extraction service powered by EasyOCR and spaCy. Automatically detects and extracts key fields — name, phone, email, company, website, and address — from business card images, with a built-in Web UI and REST API.

![Python](https://img.shields.io/badge/Python-3.10+-blue)
![Flask](https://img.shields.io/badge/Flask-latest-green)
![License](https://img.shields.io/badge/License-MIT-yellow)

---

## Features

- 📷 Supports JPG / PNG / BMP / WEBP / TIFF image formats
- 🔍 Extracts name, job title, company, phone, email, website, and address
- 🛠 Built-in OCR text correction for common EasyOCR misrecognitions
- 🌐 Drag-and-drop Web UI for quick testing
- 🔌 REST API for easy integration
- 📦 Returns structured JSON output

---

## Project Structure

```
business-card-ocr/
├── app.py              # Flask web service entry point
├── pipeline.py         # Core OCR processing pipeline
├── run_ocr.py          # Command-line entry point
├── requirements.txt    # Python dependencies
├── Dockerfile          # Container build file
├── deployment.yaml     # Kubernetes deployment config
├── service.yaml        # Kubernetes service config
└── README.md
```

---

## Local Development

### Prerequisites

- Python 3.10+
- pip

### Install Dependencies

```bash
pip install -r requirements.txt
python -m spacy download en_core_web_sm
```

### Start the Service

```bash
python app.py
```

Open http://localhost:8080 in your browser to use the Web UI.

### Command-line Usage

```bash
python run_ocr.py your_card.jpg
```

---

## API Reference

### POST /api/ocr

Upload a business card image and receive structured extracted information.

**Request**

```
POST /api/ocr
Content-Type: multipart/form-data

image: <image file>
```

**Success Response** `200 OK`

```json
{
  "result": {
    "name": "John Smith",
    "job_title": "Product Manager",
    "company": "Example Technologies Inc.",
    "phone": ["+1 415 000 0000"],
    "email": ["john.smith@example.com"],
    "website": ["www.example.com"],
    "address": "123 Main Street, San Francisco, CA 94105"
  }
}
```

**curl Example**

```bash
curl -X POST \
  -F "image=@business_card.jpg" \
  http://localhost:8080/api/ocr
```

---

## Deployment

The service is containerized and can be deployed to any Docker-compatible environment.

### GCP Cloud Run

Build and deploy using Cloud Build and Cloud Run for a fully managed, serverless setup.

```bash
# Build image
gcloud builds submit --tag <IMAGE_URL> --timeout=30m .

# Deploy
gcloud run deploy business-card-ocr --image <IMAGE_URL> --memory 4Gi --cpu 2
```

### Kubernetes (GKE)

Kubernetes config files are included for cluster-based deployment.

```bash
kubectl apply -f deployment.yaml
kubectl apply -f service.yaml
```

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `PORT` | `8080` | Port the service listens on |

---

## License

This project is licensed under the [MIT License](LICENSE).
