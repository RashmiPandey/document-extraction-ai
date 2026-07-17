from sentence_transformers import CrossEncoder

print("Loading ncbi/MedCPT-Cross-Encoder...")
model = CrossEncoder("ncbi/MedCPT-Cross-Encoder")

# 1. Perfect Medical Match
q1 = "What is the prescribed catheterization frequency?"
a1 = "The patient is instructed to perform clean intermittent catheterization (CIC) 4 to 6 times daily."

# 2. Vague / Partial Match
q2 = "Does the patient have hypertension?"
a2 = "Patient history notes elevated blood pressure readings during the last three clinic visits, though no formal medication has been prescribed yet."

# 3. Completely Irrelevant (Visual Fallback trigger)
q3 = "What does the graph on page 3 show?"
a3 = "The patient is instructed to perform clean intermittent catheterization (CIC) 4 to 6 times daily."

scores = model.predict([
    (q1, a1),
    (q2, a2),
    (q3, a3)
])

print("\n--- MedCPT-Cross-Encoder Score Test ---")
print(f"1. Exact Medical Match:\n   Q: {q1}\n   A: {a1}\n   Score: {float(scores[0]):.4f}")
print(f"\n2. Partial Medical Match:\n   Q: {q2}\n   A: {a2}\n   Score: {float(scores[1]):.4f}")
print(f"\n3. Visual Question (Irrelevant Text):\n   Q: {q3}\n   A: {a3}\n   Score: {float(scores[2]):.4f}")
print("---------------------------------------\n")
