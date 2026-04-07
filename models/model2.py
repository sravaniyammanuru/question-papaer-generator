'''import pandas as pd

# Load the CSV data
data = pd.read_csv('./training_data.csv')  # Replace with your actual file path

# Count the number of questions for each Bloom level
bloom_level_counts = data['BloomLevel'].value_counts()

# Display the count of questions for each Bloom level
print(bloom_level_counts)
'''

import nltk
from nltk import wordnet

print(nltk.data.path)
nltk.download('wordnet')
nltk.download('omw-1.4')