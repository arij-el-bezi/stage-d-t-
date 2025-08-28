import os
import subprocess
import pdfplumber
from docx import Document
import json
import re
import http.client
import urllib.parse
from jinja2 import Environment, FileSystemLoader
from weasyprint import HTML
import pytesseract
from pdf2image import convert_from_path

# -------------------------------
# Load resume from txt/pdf/docx
# -------------------------------

def load_resume_text():
    base = os.path.join(os.path.dirname(__file__), "..", "data")
    for ext in [".txt", ".pdf", ".docx"]:
        path = os.path.join(base, f"resume{ext}")
        if os.path.exists(path):
            try:
                if ext == ".txt":
                    with open(path, "r", encoding="utf-8", errors="ignore") as f:
                        return f.read()
                elif ext == ".pdf":
                    try:
                        with pdfplumber.open(path) as pdf:
                            text = "\n".join(p.extract_text() for p in pdf.pages if p.extract_text())
                            if text.strip():
                                return text
                    except Exception as e:
                        print(f"⚠️ pdfplumber failed: {e}. Trying OCR fallback...")
                        from pdf2image import convert_from_path
                        import pytesseract
                        images = convert_from_path(path)
                        ocr_text = ""
                        for image in images:
                            ocr_text += pytesseract.image_to_string(image)
                        return ocr_text
                elif ext == ".docx":
                    from docx import Document
                    doc = Document(path)
                    return "\n".join(p.text for p in doc.paragraphs)
            except Exception as e:
                print(f"❌ Failed reading {path}: {e}")
    raise FileNotFoundError("No valid resume file found in /data.")


# -------------------------------
# Extract LinkedIn URL
# -------------------------------
def extract_linkedin_url(text):
    matches = re.findall(r"https?://(?:www\.)?linkedin\.com/in/[a-zA-Z0-9\-_]+", text)
    return matches[0] if matches else None

# -------------------------------
# Scrape LinkedIn posts
# -------------------------------
def scrape_linkedin_via_api(linkedin_url):
    encoded_url = urllib.parse.quote(linkedin_url)
    conn = http.client.HTTPSConnection("fresh-linkedin-profile-data.p.rapidapi.com")

    headers = {
        'x-rapidapi-key': "6e2a3c6e6fmsh655f7c33ba443bfp14ac92jsn0fd144ef5609",
        'x-rapidapi-host': "fresh-linkedin-profile-data.p.rapidapi.com"
    }

    endpoint = f"/get-profile-posts?linkedin_url={encoded_url}"
    conn.request("GET", endpoint, headers=headers)

    res = conn.getresponse()
    data = res.read()
    try:
        return json.loads(data.decode("utf-8"))
    except json.JSONDecodeError:
        print("❌ Failed to decode LinkedIn API response.")
        return {}

def save_linkedin_data(data, output_path="../output/linkedin_infos.json"):
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    print(f"✅ LinkedIn info saved to: {output_path}")

def load_linkedin_posts(path="../output/linkedin_infos.json"):
    if not os.path.exists(path):
        return ""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
        return "\n".join(post.get("textContent", "") for post in data.get("data", []) if post.get("textContent"))

# -------------------------------
# LLM Invocation
# -------------------------------
def ask_ollama(prompt, model="mistral"):
    process = subprocess.Popen(
        ["ollama", "run", model , "--format" , "json"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE
    )
    output, error = process.communicate(input=prompt.encode())
    return output.decode()

# -------------------------------
# Parse Resume via LLM
# -------------------------------
def extract_info_from_text(text):
    prompt = f""" 
You are a resume parser.
Return ONLY valid JSON. No markdown, no text, no explanations.
Rules:
- Do not remove any informations from the condidates resume extract every field
- Do not omit any work experience, project, tool, education, skill, or certification.
- Preserve all experiences, even internships, student projects, or minor roles.
- Preserve all education entries (degree, institution, dates).
- Preserve all tools and technologies mentioned.
- If some fields are missing, use empty strings or empty lists.
- Use  JSON structure to extract those fields 
  - full_name 
  - email 
  - phone_number 
  - skills (list) 
  - certificates (list) 
  - projects (list) 
  - education (list) 
  - work_experience: list of objects with job_title, company, duration, tasks (list), tools (list) 
  - languages (list) 
  - linkedin profile (if available)
  - sof skills (if available)
  - Methodologie (if available)  
Resume:
{text}
"""        
    raw = ask_ollama(prompt)

    # --- Extract only JSON from response ---
    # This regex is more permissive and looks for the first '{' and the last '}'
    match = re.search(r"\{[\s\S]*\}", raw)
    if not match:
        print("❌ No JSON found in response. First 300 chars:")
        print(raw[:300])
        raise ValueError("No valid JSON found in resume parsing.")

    candidate = match.group(0).strip()

    try:
        return json.loads(candidate)
    except json.JSONDecodeError as e:
        # If the direct parse fails, try to find and clean a JSON-like block
        print(f"⚠️ Initial JSON decode failed: {e}. Trying robust extraction.")
        
        # This will remove any text before the first '{' and after the last '}'
        try:
            start_index = raw.find('{')
            end_index = raw.rfind('}')
            if start_index != -1 and end_index != -1:
                json_string = raw[start_index : end_index + 1]
                
                # Use a more aggressive cleanup
                cleaned_string = re.sub(r'```json|```|\n', '', json_string)
                
                return json.loads(cleaned_string)
        except Exception as e:
            print(f"❌ Robust JSON parsing failed: {e}")
            raise ValueError("No valid JSON found in resume parsing.") from e
        
# -------------------------------
# Enrichment Prompt
# -------------------------------
def suggest_structured_enrichment(parsed_cv, linkedin_posts):
    prompt = f"""
You are a CV enrichment assistant.

Here is the parsed CV:
{json.dumps(parsed_cv, indent=2)}

Here are LinkedIn posts from the user:
{linkedin_posts}

From these posts, extract and return only missing structured CV fields:
{{
  "skills": [],
  "certificates": [],
  "languages": [],
  "work_experience": [], 
  "other_relevant_info": ""
}}

Only return valid JSON. Avoid repeating data already in the CV.
"""
    response = ask_ollama(prompt)
    match = re.search(r"\{.*\}", response, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except:
            print("⚠️ Could not parse enrichment JSON.")
            return {}
    else:
        return {}

# -------------------------------
# Job Matching Prompt
# -------------------------------
def match_cv_to_job_description(parsed_data, job_description):
    schema = """{
  "full_name": "",
  "email": "",
  "phone_number": "",
  "skills": [],
  "certificates": [],
  "projects": [],
  "education": [],
  "work_experience": [],
  "languages": [],
  "linkedin_profile": ""
}"""

    example_transformation = """{
  "work_experience": [
    {
      "job_title": "QA Automation Engineer / QA Manager",
      "company": "Company X",
      "duration": "2020 – 2024",
      "tasks": [
        "Led a 15-member QA team, driving automation and manual testing initiatives",
        "Developed and executed API & UI automation with Cypress, improving test coverage and release quality",
        "Defined QA strategies and ensured timely deliveries"
      ],
      "tools": ["Cypress", "Automation", "API Testing"]
    },
    {
      "job_title": "Trainer & Full-Stack Developer Intern",
      "company": "Gravity Colombo Pvt Ltd",
      "duration": "Jan 2024 – Jul 2024",
      "tasks": [
        "Built applications with Next.js and Hasura GraphQL",
        "Optimized database queries via ORM",
        "Trained junior developers and fostered collaboration across teams"
      ],
      "tools": ["Next.js", "GraphQL", "ORM"]
    }
  ]
}"""

    prompt = f"""
You are a professional resume optimizer.

TASK: Adapt the following candidate CV to fit the job description.  

Return ONLY valid JSON. No markdown, no text, no explanations.
---
{job_description}
---

Guidelines:
1. **Structure**: Keep the same JSON structure as input:
{schema}

2. **Relevance**:
   - Prioritize skills, experiences, and achievements that match the job description.
   - Rearrange or rewrite bullet points to emphasize keywords and phrases from the job description.

3. **Quantify Achievements**:
   - Where possible, add measurable outcomes (e.g., "Improved efficiency by 25%").
   - If no metrics are provided in the input, infer reasonable ones based on context.

4. **Job Fit Summary**:
   - Add or rewrite a `summary` field: a 3–5 line paragraph where the candidate speaks in first person, clearly highlighting relevant certifications, projects, internships, or education that match the job (even if indirect, e.g. RHCSA → Linux admin skills).

5. **Output Requirement**:
   - Output valid JSON only.
   - Do not include markdown, explanations, or extra commentary.
   
Rules:
1. Keep the same JSON structure as input (keys: full_name, email, phone_number, skills, certificates, projects, education, work_experience, languages, linkedin_profile).
2. Modify, enrich, rephrase and rewrite skills, work_experience , tasks, and summary fields to match the job description but never delete experiences or degrees.
3. Add measurable outcomes where possible.
4. Do not remove fields.
5. Output valid JSON only.
6. Do not remove any existing work_experience, education, or skills.
7. Add a new field `"summary"` (3–5 lines, first person) aligned with the job description.
8. Always keep all certificates, projects, and tools mentioned in the input.
9. Output valid JSON only.


Find connections between the candidate's experiences (projects, internships, jobs), certifications, and education with what the job requires.

Explain clearly and concisely how this candidate matches the role, even implicitly (e.g. Linux admin skills from RHCSA, VPN knowledge from a project, etc).

Using the candidate's resume (below), write a paragraph where the candidate explains in first person why they are a good fit for the job. They should clearly highlight relevant certifications, projects, internships, or education that match the job — even if the link is indirect (e.g. RHCSA → Linux admin skills, VPN project → VPN knowledge).




EXAMPLE TRANSFORMATION:
{example_transformation}

JOB DESCRIPTION:
{job_description}

ORIGINAL ENRICHED CV:
{json.dumps(parsed_data, indent=2)}

Output VALID JSON.
"""
    raw = ask_ollama(prompt)

    # --- Try to clean JSON robustly ---
    match = re.search(r"\{[\s\S]*\}", raw)
    if match:
        candidate = match.group(0).strip()
    else:
        candidate = raw.strip().strip("```").strip()

    return candidate

# -------------------------------
# Merge Enrichment
# -------------------------------

def merge_enrichment(parsed_data, enrichment):
    for key, value in enrichment.items():
        if key in parsed_data:
            if isinstance(parsed_data[key], list) and isinstance(value, list):
                # If list of dicts → deduplicate by JSON string
                if parsed_data[key] and isinstance(parsed_data[key][0], dict):
                    existing_set = {json.dumps(item, sort_keys=True) for item in parsed_data[key]}
                    for item in value:
                        if json.dumps(item, sort_keys=True) not in existing_set:
                            parsed_data[key].append(item)
                            existing_set.add(json.dumps(item, sort_keys=True))
                else:
                    # List of strings/numbers
                    parsed_data[key] = list(set(parsed_data[key] + value))
            elif isinstance(parsed_data[key], str) and isinstance(value, str):
                parsed_data[key] += "\n" + value
        else:
            parsed_data[key] = value
    return parsed_data
# -------------------------------
# Render & Generate PDF
# -------------------------------
def render_template(data):
    template_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "templates"))
    env = Environment(loader=FileSystemLoader(template_dir))
    template = env.get_template("talan_cv_template.html")
    return template.render(**data)
    
def generate_pdf(html, data, output_dir="./output"):
    os.makedirs(output_dir, exist_ok=True)

    # default filename
    filename = "final_cv.pdf"

    # use candidate name if available
    if "full_name" in data and data["full_name"]:
        safe_name = re.sub(r"[^a-zA-Z0-9]+", "_", data["full_name"])  # clean for filename
        filename = f"final_cv_{safe_name}.pdf"

    output_path = os.path.join(output_dir, filename)
    HTML(string=html).write_pdf(output_path)
    print(f"✅ PDF saved to: {output_path}")
    return output_path
# -------------------------------
# MAIN PIPELINE
# -------------------------------
def main(job_description):
    text = load_resume_text()
    print("✅ Resume text extracted.")

    linkedin_url = extract_linkedin_url(text)
    parsed_data = extract_info_from_text(text)
    print("✅ Parsed data from resume.")

    if linkedin_url:
        print(f"🔗 LinkedIn found: {linkedin_url}")
        parsed_data["linkedin_profile"] = linkedin_url

        linkedin_data = scrape_linkedin_via_api(linkedin_url)
        save_linkedin_data(linkedin_data)
        linkedin_posts = load_linkedin_posts()

        enrichment = suggest_structured_enrichment(parsed_data, linkedin_posts)
        parsed_data = merge_enrichment(parsed_data, enrichment)
        print("🧠 CV enriched with LinkedIn activity.")
    else:
        print("⚠️ No LinkedIn enrichment applied.")

    adaptation_json = match_cv_to_job_description(parsed_data, job_description)

    try:
        parsed_data = json.loads(adaptation_json)   # replace with adapted CV JSON
        print("✅ CV adapted to job description.")
    except json.JSONDecodeError:
        print("⚠️ Adaptation failed to return valid JSON. Keeping original enriched CV.")

    html = render_template(parsed_data)
    print("✅ HTML rendered.")
    generate_pdf(html, parsed_data)


if __name__ == "__main__":
    # fallback default if run manually
    job_description = """
    Required Skills and knowledge are : - Knowledge in terms of management of testing phases for
large program - Good Understanding of the main processes of the Wealth Management activity -
Ideally, proven expertise of Temenos Core Banking - Experience in terms of project management,
including Core Banking migration - Organizational skills - Synthetic mind - Leadership and
interpersonal skills in an international environment - Fluent in English, French is a plus
During SIT : o Ensure that the preparation phase prior to SIT is ready, understood and accepted by
the business stakeholders. o Ensure the coordination with the IT test coordinator that the
requirements for the test execution are completed.
During UAT, organize the full UAT phase : o Ensure that the preparation phase prior to UAT is ready,
understood and accepted by the business. o Ensure the optimized scheduling of the tests,
considering the objectives of the business, the availability of the various assets and interfaces and
the availability of the resources. o Mobilize the required business resources for the execution of the
test and support them during the test execution o Ensure the proper documentation of the test
execution o Ensure the proper follow up of the resolution of the defects
    """
    main(job_description)