import random
from flask import Flask, request, render_template, redirect, url_for, session, send_file, flash, jsonify
from flask_login import login_required, LoginManager, UserMixin, login_user, logout_user
from werkzeug.utils import secure_filename
import firebase_admin
from firebase_admin import credentials, firestore, db, auth
from google.cloud import storage
import pandas as pd
import pdfplumber
import joblib
import os
from cryptography.fernet import Fernet
import logging
from fpdf import FPDF
import time
from datetime import datetime, timedelta
from google.oauth2 import service_account


# Initialising the app
app = Flask(__name__)
app.secret_key = 'secretkey'  # Replace with your actual secret key
UPLOAD_FOLDER = 'uploads'  # Ensure this is the correct directory
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

# Initialize Firebase Admin SDK
cred = credentials.Certificate('credentials/firebase_credentials.json')  # Replace with the actual path to your service account key
firebase_admin.initialize_app(cred, {
    'databaseURL': 'https://paperwise-7e37a-default-rtdb.firebaseio.com/'
})
firebase_db = firebase_admin.db.reference()

# Initialize Firestore client with credentials
firestore_cred = service_account.Credentials.from_service_account_file('credentials/firebase_credentials.json')
db = firestore.Client(credentials=firestore_cred)

# Initialize Flask-Login
login_manager = LoginManager()
login_manager.init_app(app)

class User(UserMixin):
    def __init__(self, email, Name):
        self.id = email
        self.email = email
        self.name = Name 
    def get_id(self):
        return self.id

@login_manager.user_loader
def load_user(email):
    try:
        user_ref = db.collection('users').document(email)
        user_doc = user_ref.get()

        if user_doc.exists:
            user_data = user_doc.to_dict()
            return User(email=user_data['email'], Name=user_data['Name'])
        else:
            return None
    except Exception as e:
        print(f"Error fetching user: {str(e)}")
        return None 
    
def get_user_from_firestore(email):
    email = email.strip().lower()  # Normalize input
    try:
        print(f"Fetching user with email: {email}")  # Debugging
        user_ref = db.collection('users').document(email)
        user_doc = user_ref.get()

        if user_doc.exists:
            user_data = user_doc.to_dict()
            print(f"User data retrieved: {user_data}")  # Debugging
            return user_data
        else:
            print("User not found in Firestore.")
            return None
    except Exception as e:
        print(f"Error fetching user: {e}")
        return None
    
# Initialize Google Cloud Storage
gcs_client = storage.Client.from_service_account_json('credentials/gcs_credentials.json')  # Replace with the actual path to your service account key
bucket = gcs_client.bucket('paperwise_bucket')  # Replace with your actual Google Cloud Storage bucket name

model, vectorizer = None, None
output_path = r'C:\\Users\\222p1\\Downloads\\Output.pdf'
# Setup basic logging
logging.basicConfig(filename='app.log', level=logging.DEBUG)

# Loading pre-trained model
def load_model_and_vectorizer():
    global model, vectorizer
    model_path = 'models/voting_classifier.pkl'  # Ensure this path matches the saved model
    vectorizer_path = 'models/tfidf_vectorizer.pkl'

    # Load pre-trained model and vectorizer
    model = joblib.load(model_path)
    vectorizer = joblib.load(vectorizer_path)

load_model_and_vectorizer()

def load_key():
    return open("encryption/encryption.key", "rb").read()

# Encryption and Decryption
def generate_key():
    key = Fernet.generate_key()
    with open("encryption/encryption.key", "wb") as key_file:
        key_file.write(key)

def encrypt_file(content):
    key = load_key()
    f = Fernet(key)
    encrypted_content = f.encrypt(content)
    return encrypted_content

def decrypt_file(encrypted_content):
    key = load_key()
    f = Fernet(key)
    decrypted_content = f.decrypt(encrypted_content)
    return decrypted_content

def make_predictions(question_bank):
    try:
        if not question_bank:
            raise ValueError("The input question bank is empty.")
        X = vectorizer.transform(question_bank).toarray()
        predictions = model.predict(X)
        questions = pd.DataFrame({'Question': question_bank, 'BloomLevel': predictions})
        return questions
    except Exception as e:
        logging.error(f"Error while making predictions: {str(e)}")
        flash("An error occuring while making the predictions. Please try again.", "error")
        return redirect(url_for('upload_page'))
    
def validate_bloom_levels(part_a_bloom, part_b_bloom):
    valid_levels = ['K1', 'K2', 'K3', 'K4', 'K5', 'K6']
    part_a_bloom = [level.strip() for level in part_a_bloom if level.strip() in valid_levels]
    part_b_bloom = [level.strip() for level in part_b_bloom if level.strip() in valid_levels]

    if len(part_a_bloom) < 2 or len(part_b_bloom) < 5:
        raise ValueError("At least 2 Bloom levels for Part-A and 5 Bloom levels for Part-B are required.")
    return part_a_bloom, part_b_bloom

def select_questions_randomly(questions, part_a_bloom, part_b_bloom):
    def select_questions(questions, bloom_levels, num_questions):
        selected_questions = []
        for unit in range(1, 6):
            unit_questions = questions[questions['BloomLevel'].isin(bloom_levels) & (questions['Unit'] == unit)]
            unit_questions = unit_questions.sample(frac=1).reset_index(drop=True)
            selected = unit_questions.head(num_questions)
            selected_questions.append(selected)
        return pd.concat(selected_questions)

    part_a_questions = select_questions(questions, part_a_bloom, 2)
    part_b_questions = select_questions(questions, part_b_bloom, 2)
    
    return pd.concat([part_a_questions, part_b_questions])

def generate_pdf(question_df, output_path):
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Arial", size=12)
    pdf.cell(200, 10, txt="Generated Question Paper", ln=True, align='C')
    pdf.ln(10)
    for idx, row in question_df.iterrows():
        pdf.multi_cell(0, 10, f"Q{idx + 1}: {row['Question']} [Bloomlevel: {row['BloomLevel']}]", align='L')

    pdf.output(output_path)  # Save decrypted PDF

    # Encrypt the generated PDF
    with open(output_path, 'rb') as file:
        content = file.read()
    encrypted_content = encrypt_file(content)

    encrypted_pdf_path = os.path.join(app.config["UPLOAD_FOLDER"], 'encrypted_paper.pdf')
    with open(encrypted_pdf_path, 'wb') as enc_file:
        enc_file.write(encrypted_content)

    return output_path, encrypted_pdf_path  # Return both paths

# Function to upload file to Google Cloud Storage
def upload_file_to_gcs(file, destination_blob_name):
    blob = bucket.blob(destination_blob_name)
    blob.upload_from_file(file)
    print(f"File uploaded to {destination_blob_name}.")

file_retention_period = timedelta(hours=48)
# Updated cleanup_old_files function
def cleanup_old_files():
    current_time = time.time()  # Use time from the time module
    for filename in os.listdir(UPLOAD_FOLDER):
        file_path = os.path.join(UPLOAD_FOLDER, filename)
        if os.path.isfile(file_path):
            file_age = current_time - os.path.getmtime(file_path)
            if file_age > file_retention_period.total_seconds():
                try:
                    os.remove(file_path)
                    print(f"Deleted old file: {filename}")
                except Exception as e:
                    print(f"Error deleting file {filename}: {e}")

cleanup_old_files()

# Session timeout check
@app.before_request
def check_session_timeout():
    if 'login_time' in session and time.time() - session['login_time'] > 3600:
        session.clear()
        flash("Session expired. Please login again", "error")
        return redirect(url_for('index'))

# ROUTES
@app.route('/')
def home():
    return render_template('home.html')

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'GET':
        return render_template('login.html')  # Ensure login.html exists

    if request.method == 'POST':
        try:
            email = request.form.get('email')
            password = request.form.get('password')

            if not all([email, password]):
                flash("All fields are required", "error")
                return redirect(url_for('login'))  # Redirect back to login

            # User Authentication
            try:
                user_doc = db.collection('users').document(email).get()
                if user_doc.exists:
                  user_data = user_doc.to_dict()
                  if verify_password(password, user_data['password']):
                      user = User(email=user_data['email'], Name=user_data['Name'])
                      login_user(user)
                      session['login_time'] = time.time()
                      log_user_activity(email, 'login', 'successful')
                      return redirect(url_for('contents'))
                  else:
                    flash("Invalid email or password", "error")
                else:
                    flash("Invalid email or password", "error")

                # Successful login
                session.clear()
                session['user'] = email
                session['login_time'] = time.time()
                session['last_activity'] = time.time()

                log_user_activity(email, 'login', 'successful')
                return redirect(url_for('contents'))  # Redirect to dashboard after successful login

            except Exception as e:
                logging.error(f"Firebase authentication error: {str(e)}")
                flash("Authentication failed. Please try again.", "error")
                log_user_activity(email, 'login', 'failed', str(e))
                return redirect(url_for('login'))

        except Exception as e:
            logging.error(f"Login error: {str(e)}")
            flash("An error occurred. Please try again.", "error")
            return redirect(url_for('login'))

# Utility functions
def verify_password(input_password, stored_password):
    # Implement secure password verification (use hashing in production)
    return input_password == stored_password  # Replace with a secure comparison

def log_user_activity(email, action, status, details=None):
    try:
        db.collection('user_activities').add({
            'email': email,
            'action': action,
            'status': status,
            'details': details,
            'timestamp': firestore.SERVER_TIMESTAMP
        })
    except Exception as e:
        logging.error(f"Failed to log user activity: {str(e)}")

@app.route('/verify_token', methods=['POST'])
def verify_token():
    data = request.get_json()
    id_token = data.get('idToken')
    try:
        decoded_token = auth.verify_id_token(id_token)
        email= decoded_token['email']

        user = load_user(email)
        if user:
            login_user(user)
            return jsonify({'success': True})
        else:
            return jsonify({'success': False, 'message': 'User not found'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 401

@app.route('/about')
def about():
    return render_template('about.html')

@app.route('/contents') 
@login_required
def contents():
    return render_template('contents.html')

@app.route('/contact')
def contact():
    return render_template('contact.html')

@app.route('/upload')
@login_required
def upload():
    return render_template('upload.html')

# Example usage
@app.route('/upload', methods=['POST'])
def upload_file():
    if request.method == 'POST':
        file = request.files['file']
        if file and file.filename.endswith('.pdf'):
            filename = secure_filename(file.filename)
            destination_blob_name = f'uploads/{filename}'
            
            # Upload to Google Cloud Storage directly
            upload_file_to_gcs(file, destination_blob_name)
            
            # Save metadata to Firestore
            file_metadata = {
                'filename': filename,
                'upload_time': firestore.SERVER_TIMESTAMP,
                'gcs_path': destination_blob_name
            }
            db.collection('files').add(file_metadata)

            flash("File uploaded successfully. You can now generate the question paper.", "info")
            return redirect(url_for('generate_question_paper'))

    return render_template('upload.html')

@app.route('/generate', methods=['GET', 'POST'])
@login_required
def generate_question_paper():
    file_path = request.args.get('file_path')

    if not file_path or not os.path.exists(file_path):
        flash("File not found", "error")
        return redirect(url_for('upload_page'))

    questions = []
    with pdfplumber.open(file_path) as pdf:
        for page in pdf.pages:
            questions.extend(page.extract_text().split("\n"))

    # Assuming Bloom-levels are selected for Part A and B
    part_a_bloom = request.form.getlist('part_a_bloom')
    part_b_bloom = request.form.getlist('part_b_bloom')

    try:
        part_a_bloom, part_b_bloom = validate_bloom_levels(part_a_bloom, part_b_bloom)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for('upload_page'))

    question_df = make_predictions(questions)

    selected_questions = select_questions_randomly(question_df, part_a_bloom, part_b_bloom)

    pdf_output_path = os.path.join(app.config['UPLOAD_FOLDER'], 'generated_paper.pdf')
    decrypted_pdf_path = generate_pdf(selected_questions, pdf_output_path)

    session['generated_paper'] = decrypted_pdf_path

    return send_file(decrypted_pdf_path, as_attachment=True, download_name="Question_Paper.pdf")

@app.route('/logout')
def logout():
    if 'user' in session:
        user = session['user']
        logout_user()
        session.clear()
        flash("Logged out successfully", "info")
        log_user_activity(user, 'logout', 'successful')
    return redirect(url_for('index'))

@app.route('/delete_old_files')
def delete_old_files():
    cutoff_time = datetime.utcnow() - timedelta(days=30)
    blobs = bucket.list_blobs(prefix="question_papers/")

    for blob in blobs:
        if blob.time_created < cutoff_time:
            delete_from_firebase(blob.name)
    
    flash("Old files deleted from storage.", "info")
    return redirect(url_for('dashboard'))

def delete_from_firebase(blob_name):
    blob = bucket.blob(blob_name)
    blob.delete()
    print(f"Blob {blob_name} deleted.")
    
    # Also delete metadata from Firestore
    files_ref = db.collection('files')
    query = files_ref.where('gcs_path', '==', blob_name)
    for doc in query.stream():
        doc.reference.delete()
        print(f"Metadata for {blob_name} deleted from Firestore.")

@app.route('/files', methods=['GET'])
def list_files():
    files_ref = db.collection('files')
    files = files_ref.stream()
    file_list = [{'id': file.id, **file.to_dict()} for file in files]
    return jsonify(file_list)
@app.route('/download', methods=['POST'])
def download_paper():
    try:
        # Define the path to your file
        file_path = output_path 

        if os.path.exists(file_path):
            return send_file(file_path, as_attachment=True)
        else:
            return jsonify({"error": "File not found"}), 404

    except Exception as e:
        return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    app.run(debug=True)
