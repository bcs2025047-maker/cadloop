from fastapi import FastAPI

app = FastAPI(
    title="Cadloop API",
    description="AI-powered CAD generation platform",
    version="0.1.0"
)

@app.get("/")
async def root():
    return {"message": "Cadloop API is running"}

@app.get("/health")
async def health():
    return {"status": "healthy"}
