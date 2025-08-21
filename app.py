import os
from flask import Flask, request, render_template, send_file, jsonify,session,redirect, url_for, flash
import pytesseract
from pdf2image import convert_from_path
from sklearn.feature_extraction.text import TfidfVectorizer
from xhtml2pdf import pisa
import io
import google.generativeai as genai
from textblob import TextBlob
import re
import sqlite3
from werkzeug.security import generate_password_hash, check_password_hash


app = Flask(__name__,static_folder='templates')
app.config['UPLOAD_FOLDER'] = 'uploads'
app.secret_key = os.urandom(24)


pytesseract.pytesseract.tesseract_cmd = r"C:/Program Files/Tesseract-OCR/tesseract.exe"
poppler_path = r"C:/Users/91852/Downloads/Release-24.08.0-0/poppler-24.08.0/Library/bin"
os.environ['TESSDATA_PREFIX'] = r"C:/Program Files/Tesseract-OCR/tessdata"

genai.configure(api_key="AIzaSyD1LSoI5rH480Q5SRaOLG8kdstuh55OcdM")


def get_db_connection():
    conn = sqlite3.connect('users.db')
    conn.row_factory = sqlite3.Row
    return conn

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        name = request.form['name']
        email = request.form['email']
        password = generate_password_hash(request.form['password'])

        conn = get_db_connection()
        try:
            conn.execute("INSERT INTO users (name, email, password) VALUES (?, ?, ?)", 
                         (name, email, password))
            conn.commit()
            flash("Account created successfully! Please login.", "success")
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash("Email already exists. Try logging in.", "danger")
        finally:
            conn.close()
    
    return render_template('signup.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email']
        password = request.form['password']

        conn = get_db_connection()
        user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        conn.close()

        if user and check_password_hash(user['password'], password):
            session['user_id'] = user['id']
            session['user_name'] = user['name']
            return redirect(url_for('home'))
        else:
            flash("Invalid email or password.", "danger")
    
    return render_template('login.html')


def extract_text_with_ocr(pdf_path):
    images = convert_from_path(pdf_path, poppler_path=poppler_path)
    text = ""
    for image in images:
        page_text = pytesseract.image_to_string(image, lang='eng')
        text += page_text + "\n"
    return text.strip()

def extract_topics(syllabus_text):
    topics = syllabus_text.split('\n')
    return [t.strip() for t in topics if t.strip()]

def assess_topic_difficulty_with_tfidf(topics):
    vectorizer = TfidfVectorizer(stop_words='english')
    tfidf_matrix = vectorizer.fit_transform(topics)
    tfidf_scores = tfidf_matrix.sum(axis=1).A1
    return {topic: round(score, 2) for topic, score in zip(topics, tfidf_scores)}

def allocate_time_to_topics(difficulties, total_time):
    total_difficulty = sum(difficulties.values())
    
    if total_difficulty == 0:
        difficulties = {topic: 1 for topic in difficulties}
        total_difficulty = sum(difficulties.values())
    
    time_allocation = {topic: round((difficulty / total_difficulty) * total_time) for topic, difficulty in difficulties.items()}

    adjusted_allocation = {}
    for topic, time in time_allocation.items():
        if time > 180:  
            adjusted_allocation[topic] = 180
        elif time < 30: 
            adjusted_allocation[topic] = 30
        else:
            adjusted_allocation[topic] = time


    allocated_time = sum(adjusted_allocation.values())
    remaining_time = total_time - allocated_time

    if remaining_time > 0:
       
        for topic in sorted(difficulties, key=difficulties.get, reverse=True):
            if remaining_time <= 0:
                break
            if adjusted_allocation[topic] < 180:
                extra_time = min(180 - adjusted_allocation[topic], remaining_time)
                adjusted_allocation[topic] += extra_time
                remaining_time -= extra_time
    elif remaining_time < 0:
       
        for topic in sorted(difficulties, key=difficulties.get):
            if remaining_time >= 0:
                break
            if adjusted_allocation[topic] > 30:
                reduction = min(adjusted_allocation[topic] - 30, abs(remaining_time))
                adjusted_allocation[topic] -= reduction
                remaining_time += reduction

    return adjusted_allocation


def create_study_schedule(time_allocation, days, hours_per_day):
    daily_time = hours_per_day * 60
    schedule = {}
    current_day = 1
    time_remaining = daily_time
    schedule[current_day] = []

    
    allocated_topics = set()

    for topic, time in time_allocation.items():
        if topic in allocated_topics:
            continue  

        if time > time_remaining:
            current_day += 1
            if current_day > days:
                break  
            time_remaining = daily_time
            schedule[current_day] = []

        schedule[current_day].append((topic, time))
        allocated_topics.add(topic)
        time_remaining -= time

    
    for day in range(current_day + 1, days + 1):
        schedule[day] = []

    return schedule


def format_study_schedule(schedule):
    formatted = []
    for day, topics in schedule.items():
        formatted.append(f"Day {day}:")
        for topic, time in topics:
            if time >= 60:
                formatted.append(f"  - {topic} ({time // 60} hrs {time % 60} mins)")
            else:
                formatted.append(f"  - {topic} ({time} mins)")
    return formatted

def generate_pdf(template, data):
    html = render_template(template, **data)
    pdf = io.BytesIO()
    pisa.CreatePDF(io.StringIO(html), dest=pdf)
    pdf.seek(0)
    return pdf

@app.route('/')
def home():
    return render_template('index.html')

@app.route('/studyPlanner.html')
def study_planner():
    return render_template('studyPlanner.html')

@app.route('/dash.html')
def dashboard():
    return render_template('dash.html')

@app.route('/profile.html')
def profile():
    return render_template('profile.html')

@app.route('/journal.html')
def journal():
    return render_template('journal.html')

@app.route('/job.html')
def job():
    return render_template('job.html')

generated_plan = {}

@app.route('/generate_plan', methods=['POST'])
def generate_plan():
    global generated_plan
    try:
        
        file = request.files['syllabus']
        days = int(request.form['days'])
        hours_per_day = int(request.form['hours'])

        if file:
            file_path = os.path.join(app.config['UPLOAD_FOLDER'], file.filename)
            file.save(file_path)

           
            syllabus_text = extract_text_with_ocr(file_path)
            topics = extract_topics(syllabus_text)
            difficulties = assess_topic_difficulty_with_tfidf(topics)
            total_study_time = days * hours_per_day * 60
            time_allocation = allocate_time_to_topics(difficulties, total_study_time)
            schedule = create_study_schedule(time_allocation, days, hours_per_day)
            formatted_schedule = format_study_schedule(schedule)

            generated_plan = schedule

            return render_template('schedule.html', schedule=formatted_schedule)

        else:
            return "No file uploaded. Please upload a syllabus file.", 400

    except ValueError as ve:
        return render_template('error.html', message="Invalid inputs. Please adjust your parameters.")
    except Exception as e:
        return f"Error: {str(e)}", 500

@app.route('/download_plan', methods=['POST'])
def download_plan():
    try:
        schedule_data = request.form.get('schedule')
        schedule_lines = schedule_data.split('\n')

        pdf = generate_pdf('schedule_pdf.html', {'schedule': schedule_lines})

        return send_file(pdf, as_attachment=True, download_name='study_plan.pdf', mimetype='application/pdf')

    except Exception as e:
        return f"Error: {str(e)}", 500

@app.route('/tasks.html')
def tasks():
    global generated_plan
    if not generated_plan:
        return "No plan generated yet. Please generate a plan first.", 400

    tasks_data = []
    for day, topics in generated_plan.items():
        tasks_data.append({
            "day": day,
            "tasks": [{"topic": t[0], "time": t[1]} for t in topics]
        })

    return render_template('tasks.html', tasks=tasks_data)


generation_config = {
    "temperature": 1,
    "top_p": 0.95,
    "top_k": 40,
    "max_output_tokens": 8192,
    "response_mime_type": "text/plain",
}

model = genai.GenerativeModel(
    model_name="gemini-2.0-flash-exp",
    generation_config=generation_config,
)

def GenerateResponse(input_text):
    prompt = f"You are a quiz generator. Generate 3 quiz questions for each topic provided by the user with exactly four options and the correct answer at the end.\n"\
             f"For example:\n"\
             f"input: Control Statements, Arrays, Strings\n"\
             f"output:\n"\
             f"Q1: How many types of inheritance can be supported by Java?\n"\
             f"Options: 1) 1  2) 2  3) 3  4) 4\n"\
             f"Answer: 3) 3\n"\
             f"Q2: What is the size of an int in Java?\n"\
             f"Options: 1) 4 bytes  2) 8 bytes  3) 2 bytes  4) 16 bytes\n"\
             f"Answer: 1) 4 bytes\n"\
             f"Q3: What is the default value of a boolean in Java?\n"\
             f"Options: 1) true  2) false  3) null  4) undefined\n"\
             f"Answer: 2) false\n"\
             f"input: {input_text}\n"\
             f"output: "
    response = model.generate_content([prompt])
    return response

def format_response(response_text):
    
    key_points_start = response_text.find("Key Points:")
    resources_start = response_text.find("Resources:")
    
    key_points = response_text[key_points_start:resources_start].strip()
    resources = response_text[resources_start:].strip()

    formatted = f"""
    <div>
        <h3>Key Points:</h3>
        <pre>{key_points}</pre>
        <h3>Resources:</h3>
        <pre>{resources}</pre>
    </div>
    """
    return formatted

def GenerateSource(input_text):

    prompt = f"you are a key points and web resource locator, so generate key points for a recall purpose and provide related reference links to the topics given by the user. For example:\n\n" \
             f"input: Control Statements, Arrays, Strings\n" \
             f"output:\n" \
             f"Control Statements" \
             f"Key Points : if statement checks a condition and executes a block of code if it's true.elif (else if) allows for multiple conditions to be checked.else executes a block of code when none of the conditions in the if or elif statements are true.\n" \
             f"Resources : https://www.geeksforgeeks.org/loops-and-control-statements-continue-break-and-pass-in-python/" \
             f"input: {input_text}\n" \
             f"output: "
    
    response = model.generate_content([prompt])

    if response.candidates:
        content = response.candidates[0].content.parts[0].text
    else:
        content = "No content generated."

    formatted_content = format_response(content)
    
    return formatted_content


@app.route('/generate-quiz', methods=['POST'])
def generate_quiz():
    topics = request.json.get('topics', [])
    input_text = ', '.join(topics)

    quiz_response = GenerateResponse(input_text)
    print(quiz_response)

    if isinstance(quiz_response, str):
        quiz_text = quiz_response
    elif hasattr(quiz_response, 'text'):
        quiz_text = quiz_response.text
    elif hasattr(quiz_response, 'parts'):
        quiz_text = quiz_response.parts[0].text
    else:
        return "Quiz generation failed."

    questions = []
    correct_answers = {}  # Store correct answers

    current_question = None
    for line in quiz_text.split("\n"):
        line = line.strip()
        
        # Detect question
        if line.startswith("Q"):
            if current_question:
                questions.append(current_question)
            current_question = {"question": line, "options": []}

        # Detect options
        elif line.startswith("Options:"):
            options = re.findall(r'(\d\)\s[^\d]+)', line)  # Captures "1) text", "2) text", etc.
            clean_options = [opt.strip() for opt in options if opt][:4]
            current_question["options"] = clean_options

        # Detect correct answer
        elif line.startswith("Answer:"):
            correct_answer = line.replace("Answer:", "").strip()
            correct_answers[current_question["question"]] = correct_answer

    if current_question:
        questions.append(current_question)

    session['correct_answers'] = correct_answers  # Store answers in session

    return render_template('quiz_page.html', quiz=questions)

@app.route('/submit-quiz', methods=['POST'])
def submit_quiz():
    correct_answers = session.get('correct_answers', {})
    user_answers = request.form.to_dict()

    score = 0
    total_questions = len(correct_answers)
    feedback = []

    for question, correct_answer in correct_answers.items():
        user_answer = user_answers.get(question, "No answer")
        if user_answer.strip() == correct_answer.strip():
            score += 1
            feedback.append(f"✔ Correct: {question}")
        else:
            feedback.append(f"❌ Incorrect: {question} | Correct answer: {correct_answer}")

    return render_template('quiz_result.html', score=score, total=total_questions, feedback=feedback)

@app.route('/generate-source', methods=['POST'])
def generate_source():
    topics = request.json.get('topics', [])
    input_text = ', '.join(topics)

    source_response = GenerateSource(input_text)
    print(source_response)

    return render_template('source_page.html', sources=source_response)

def analyze_emotion(journal_text):
    blob = TextBlob(journal_text)
    sentiment = blob.sentiment.polarity  

    if sentiment < -0.7:
        emotion = "angry"
    elif sentiment < -0.3:
        emotion = "stressed"
    elif sentiment < 0.1:
        emotion = "anxious"
    elif sentiment < 0.5:
        emotion = "neutral"
    elif sentiment < 0.8:
        emotion = "hopeful"
    else:
        emotion = "happy"
    
    return emotion

def format_suggestions(suggestions):
    formatted_suggestions = []
    points = suggestions.split("\n")
    for i, point in enumerate(points):
        formatted_suggestions.append(f"{i + 1}. {point.strip()}")
    return "\n".join(formatted_suggestions)

def GenerateSuggestion(input_text, emotion):
    prompt = f"You are an emotion-aware assistant. The user has reported feeling {emotion}. Based on this emotion, generate exactly two concise, actionable suggestions. Do not include any introductory phrases. Just provide the two suggestions in separate lines.\n\nUser's journal entry: {input_text}\n\nSuggestions:"
    
    response = model.generate_content([prompt])
    suggestions = response.text.strip().split("\n")

    return "\n".join([s.strip("* ") for s in suggestions if s.strip()])

def GeneratePersonalized(input_text, emotion):
    study_plan_prompt = f"""
    You are an AI assistant analyzing a student's learning journal.
    Identify their struggles, suggest a concise study plan with necessary web resources. Keep responses short with only key points. Do not include 
    unnecessary introductions—only list the points.

    User's journal entry: {input_text}

    Provide a structured response in this exact format:

    Struggles:
    - (Point 1)
    - (Point 2)

    Study Plan:
    - (Step 1)
    - (Step 2)

    """

    response = model.generate_content([study_plan_prompt])
    persona=response.text.strip().split("\n")
    return "\n".join([s.strip("* ") for s in persona if s.strip()])


@app.route('/generate-journal-tips', methods=['POST'])
def generate_journal_tips():

    entry_title = request.form['entryTitle']
    journal_entry = request.form['entryContent']

    emotion = analyze_emotion(journal_entry)

    suggestions = GenerateSuggestion(journal_entry, emotion)

    Personalized=GeneratePersonalized(journal_entry,emotion)

    return render_template('journal.html', entry_title=entry_title, journal_entry=journal_entry, suggestions=suggestions,personalized=Personalized)

def generate_interview_questions(company_name):
    """Fetch and format interview questions for the given company."""
    response = model.generate_content([ 
        "You are an AI that provides interview questions based on company names.",
        f"input: {company_name}",
        "output: "
    ])
    
    # If no content is generated, return a fallback message
    if not response or not response.text.strip():
        return "No questions found."
    
    # Process the content: Add line breaks where needed and format sections
    raw_content = response.text.strip()
    
    # Replace double newlines with paragraph breaks
    formatted_content = raw_content.replace("\n\n", "<p></p>")
    
    # Further format content, e.g., turn questions into <ul><li> lists, handle headings
    formatted_content = formatted_content.replace("\n", "<br>")  # Replace single newlines with <br> tags
    
    return formatted_content

@app.route("/generate-interview-questions", methods=["POST"])
def generate_questions():
    company_name = request.form.get("company_name")
    
    if not company_name:
        return render_template("job.html", interview_questions="Please enter a company name.", company_name="")
    
    # Generate interview questions from the API or function
    questions = generate_interview_questions(company_name)
    
    # Return the formatted questions to the template
    return render_template("job.html", interview_questions=questions, company_name=company_name)

if __name__ == '__main__':
    if not os.path.exists(app.config['UPLOAD_FOLDER']):
        os.makedirs(app.config['UPLOAD_FOLDER'])
    app.run(debug=True)