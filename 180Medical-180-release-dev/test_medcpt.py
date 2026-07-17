from sentence_transformers import CrossEncoder

model = CrossEncoder("ncbi/MedCPT-Cross-Encoder")
scores = model.predict([
    ("What is the frequency?", "The patient should catheterize 4 times a day."),
    ("What is the frequency?", "The sun is shining today."),
    ("Diagnosis?", "Permanent urinary retention is noted in the chart.")
])
print(f"Raw scores: {scores}")
