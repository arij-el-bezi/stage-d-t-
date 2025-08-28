""" from flask import Flask, request, render_template, send_file
import os

app = Flask(__name__)
DATA_DIR = os.path.join(os.path.dirname(__file__), "data")

@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        file = request.files["resume"]
        if file:
            ext = os.path.splitext(file.filename)[1].lower()
            if ext not in [".pdf", ".docx", ".txt"]:
                return "❌ Only PDF, DOCX, or TXT files are allowed.", 400
            
            save_path = os.path.join(DATA_DIR, f"resume{ext}")
            file.save(save_path)  # overwrite old one
            print(f"✅ Resume uploaded and saved as {save_path}")

            # Run your pipeline
            from src.run_full_pipeline import main
            main()

            # Return final CV
            final_cv_path = os.path.join("output", "final_cv.pdf")
            return send_file(final_cv_path, as_attachment=True)

    return render_template("index.html")
if __name__ == "__main__":
    app.run(debug=True)
    input("Press Enter to close...")
 """
 
from flask import Flask, request, render_template, send_file
import os

app = Flask(__name__)
DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        file = request.files["resume"]
        job_description = request.form.get("job_description", "").strip()

        if not job_description:
            return "❌ Please provide a job description.", 400

        if file:
            ext = os.path.splitext(file.filename)[1].lower()
            if ext not in [".pdf", ".docx", ".txt"]:
                return "❌ Only PDF, DOCX, or TXT files are allowed.", 400
            
            save_path = os.path.join(DATA_DIR, f"resume{ext}")
            file.save(save_path)  # overwrite old one
            print(f"✅ Resume uploaded and saved as {save_path}")

            # Run your pipeline with job description
            from src.run_full_pipeline import main
            main(job_description)   # <-- pass it here

            # Return final CV
            final_cv_path = os.path.join("output", "final_cv.pdf")
            return send_file(final_cv_path, as_attachment=True)

    return render_template("index.html")

if __name__ == "__main__":
    app.run(debug=True)
    input("Press Enter to close...")