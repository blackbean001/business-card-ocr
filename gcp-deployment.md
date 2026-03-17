## install
# install dependency
apt-get install -y curl apt-transport-https ca-certificates gnupg
# add Google software origin
echo "deb [signed-by=/usr/share/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt cloud-sdk main" \
  | sudo tee /etc/apt/sources.list.d/google-cloud-sdk.list
# import signature key
curl https://packages.cloud.google.com/apt/doc/apt-key.gpg \
  | sudo apt-key --keyring /usr/share/keyrings/cloud.google.gpg add -
# install gcp
sudo apt-get update && sudo apt-get install google-cloud-cli
# verification
gcloud version
# initialization (login + create/select project)
gcloud init

## create project
# login
gcloud auth login
# create project
gcloud projects create bcard-ocr-jason-2026 --name="Business Card OCR"
gcloud config set project bcard-ocr-jason-2026
# bind billing account
gcloud billing accounts list
gcloud billing projects link bcard-ocr-jason-2026 \
    --billing-account=01ABCD-EF1234-56789

## project verification
gcloud projects list
gcloud config get-value project

## launch api
gcloud services enable \
    run.googleapis.com \
    cloudbuild.googleapis.com \
    containerregistry.googleapis.com \
    artifactregistry.googleapis.com

## prepare directory and files
business-card-ocr/
├── app.py
├── pipeline.py
├── requirements.txt
├── Dockerfile
└── .dockerignore

**requirements.txt**：
flask
gevent
easyocr
spacy
Pillow

## prepare Dockerfile
Dockerfile

## build and push images
gcloud artifacts repositories create ocr-repo \
    --repository-format=docker \
    --location=asia-east1 \
    --description="Business Card OCR"
gcloud auth configure-docker asia-east1-docker.pkg.dev
cd business-card-ocr/

# local build
docker build -t asia-east1-docker.pkg.dev/bcard-ocr-jason-2026/ocr-repo/bcard-ocr:v1 .
# cloud build
gcloud config list
gcloud config set project bcard-ocr-jason-2026
gcloud services enable \
    cloudbuild.googleapis.com \
    artifactregistry.googleapis.com \
    run.googleapis.com
gcloud artifacts repositories create ocr-repo \
    --repository-format=docker \
    --location=asia-east1 \
    --description="Business Card OCR"
gcloud builds submit \
    --tag asia-east1-docker.pkg.dev/bcard-ocr-ls-2024/ocr-repo/bcard-ocr:v1 \
    --timeout=30m .

gcloud builds submit \
    --tag asia-east1-docker.pkg.dev/bcard-ocr-jason-2026/ocr-repo/bcard-ocr:v1
docker push asia-east1-docker.pkg.dev/bcard-ocr-jason-2026/ocr-repo/bcard-ocr:v1

## deploy to CloudRun
gcloud run deploy business-card-ocr \
    --image asia-east1-docker.pkg.dev/bcard-ocr-jason-2026/ocr-repo/bcard-ocr:v1 \
    --region asia-east1 \
    --platform managed \
    --memory 4Gi \
    --cpu 2 \
    --timeout 120 \
    --concurrency 4 \
    --min-instances 0 \
    --max-instances 3 \
    --allow-unauthenticated
# get URL
gcloud run services describe bcard-ocr-jason-2026 \
    --region asia-east1 \
    --format "value(status.url)"
# test api
curl -X POST \
    -F "image=@your_card.jpg" \
    https://bcard-ocr-jason-2026xxxxxxx-de.a.run.app/api/ocr



## Kubernetes deployment
gcloud services enable container.googleapis.com
gcloud container clusters create-auto ocr-cluster \
    --region asia-east1 \
    --project bcard-ocr-jason-2026
gcloud container clusters get-credentials ocr-cluster \
    --region asia-east1 \
    --project bcard-ocr-jason-2026
# prepare deployment.yaml and service.yaml
kubectl apply -f deployment.yaml
kubectl apply -f service.yaml
kubectl get pods
kubectl get service business-card-ocr-svc
kubectl logs -f deployment/business-card-ocr
# update images
gcloud builds submit \
    --tag asia-east1-docker.pkg.dev/bcard-ocr-jason-2026/ocr-repo/bcard-ocr:v2 \
    --timeout=30m .
kubectl set image deployment/business-card-ocr \
    bcard-ocr=asia-east1-docker.pkg.dev/bcard-ocr-jason-2026/ocr-repo/bcard-ocr:v2
# delete cluster
gcloud container clusters delete ocr-cluster --region asia-east1




