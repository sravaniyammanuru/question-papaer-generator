import pandas as pd
import numpy as np
import os
from sklearn.model_selection import train_test_split, GridSearchCV, StratifiedKFold
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.ensemble import RandomForestClassifier, VotingClassifier
from sklearn.metrics import classification_report, accuracy_score
from imblearn.over_sampling import SMOTE, ADASYN
from sklearn.preprocessing import LabelEncoder
import xgboost as xgb
import joblib
import nltk
from nltk.corpus import stopwords
from nltk.tokenize import word_tokenize
from nltk.stem import WordNetLemmatizer
import string
from PyPDF2 import PdfReader
import random


# NLTK Downloads
nltk.download('punkt')
nltk.download('stopwords')
nltk.download('wordnet')
nltk.download('omw-1.4')

# Check if training data exists
if not os.path.exists('training_data.csv'):
    raise FileNotFoundError("The dataset file 'training_data.csv' is missing.")

# Load training dataset
data = pd.read_csv('training_data.csv')

# Data Cleaning and Preprocessing
data['BloomLevel'] = data['BloomLevel'].str.upper()
data.dropna(subset=['Question', 'BloomLevel'], inplace=True)

if 'MARKS' in data.columns:
    data['MARKS'].fillna(data['MARKS'].median(), inplace=True)

lemmatizer = WordNetLemmatizer()
stop_words = set(stopwords.words('english'))

def preprocess_text(text):
    text = ''.join([char.lower() for char in text if char not in string.punctuation])
    words = word_tokenize(text)
    words = [lemmatizer.lemmatize(word) for word in words if word not in stop_words]
    return ' '.join(words)

data['Processed_Question'] = data['Question'].apply(preprocess_text)

# Encode Bloom levels
label_encoder = LabelEncoder()
data['Encoded_BloomLevel'] = label_encoder.fit_transform(data['BloomLevel'])

# Train-Test Split
X = data['Processed_Question']
y = data['Encoded_BloomLevel']
X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, stratify=y, random_state=42)

# TF-IDF Vectorization
vectorizer = TfidfVectorizer(ngram_range=(1, 2), max_features=5000)
X_train_tfidf = vectorizer.fit_transform(X_train)
X_test_tfidf = vectorizer.transform(X_test)

# Class Imbalance Handling with ADASYN
smote = SMOTE(random_state=42)
X_train_res, y_train_res = smote.fit_resample(X_train_tfidf, y_train)

# Calculate scale_pos_weight for XGBoost
class_counts = np.bincount(y_train_res)
scale_pos_weight = class_counts[0] / class_counts[1] if len(class_counts) > 1 else 1

# Hyperparameter tuning for RandomForestClassifier
rf_params = {
    'n_estimators': [100, 200, 300],
    'max_depth': [10, 20, 30],
    'min_samples_split': [2, 5, 10],
    'class_weight': ['balanced', None]
}

rf_grid = GridSearchCV(RandomForestClassifier(random_state=42), rf_params, cv=StratifiedKFold(n_splits=5), scoring='accuracy')
rf_grid.fit(X_train_res, y_train_res)
best_rf = rf_grid.best_estimator_

# Hyperparameter tuning for XGBoost
xgb_params = {
    'learning_rate': [0.01, 0.1, 0.2],
    'max_depth': [6, 10, 15],
    'subsample': [0.6, 0.8, 1.0],
    'colsample_bytree': [0.6, 0.8, 1.0]
}

xgb_grid = GridSearchCV(xgb.XGBClassifier(objective='multi:softmax', num_class=len(label_encoder.classes_), random_state=42), xgb_params, cv=StratifiedKFold(n_splits=5), scoring='accuracy')
xgb_grid.fit(X_train_res, y_train_res, sample_weight=[scale_pos_weight if y == 1 else 1 for y in y_train_res])
best_xgb = xgb_grid.best_estimator_

# Ensemble model
voting_clf = VotingClassifier(estimators=[('rf', best_rf), ('xgb', best_xgb)], voting='soft')
voting_clf.fit(X_train_res, y_train_res)

# Save models
joblib.dump(vectorizer, 'models/tfidf_vectorizer.pkl')
joblib.dump(label_encoder, 'models/label_encoder.pkl')
joblib.dump(voting_clf, 'models/voting_classifier.pkl')

# PDF Classification Function to classify questions from PDF
def classify_pdf(input_pdf):
    reader = PdfReader(input_pdf)
    pages = [page.extract_text() for page in reader.pages if page.extract_text()]

    all_questions = []
    for text in pages:
        all_questions.extend(text.split('\n'))

    classified_questions = []
    for question in all_questions:
        processed_question = preprocess_text(question)
        if processed_question.strip():
            tfidf_features = vectorizer.transform([processed_question])
            predicted_label = voting_clf.predict(tfidf_features)[0]
            bloom_level = label_encoder.inverse_transform([predicted_label])[0]
            # Assign marks randomly (can be adjusted as needed)
            marks = random.choice([1, 2, 3, 4])
            classified_questions.append({
                "question": question,
                "bloom_level": bloom_level,
                "marks": marks
            })
    return classified_questions

# Generate Question Paper based on conditions
def generate_question_paper(classified_questions, bloom_levels, marks_per_level, total_marks):
    selected_questions = []
    
    for bloom_level in bloom_levels:
        level_questions = [q for q in classified_questions if q['bloom_level'] == bloom_level]
        random.shuffle(level_questions)
        selected_level_questions = level_questions[:marks_per_level.get(bloom_level, 0)]
        selected_questions.extend(selected_level_questions)

    # Ensure total marks meet the required sum
    current_marks = sum(q['marks'] for q in selected_questions)
    if current_marks < total_marks:
        remaining_marks = total_marks - current_marks
        additional_questions = [q for q in classified_questions if q not in selected_questions]
        random.shuffle(additional_questions)
        additional_selected = additional_questions[:remaining_marks]
        selected_questions.extend(additional_selected)

    return selected_questions

# Evaluate the model
y_pred = voting_clf.predict(X_test_tfidf)
print("Classification Report:\n", classification_report(y_test, y_pred))
print("Accuracy Score:", accuracy_score(y_test, y_pred))
