"""Technical domain entailment and equivalence mapping.

Recognizes when explicit industry technologies/tools technically entail a broader
requirement (e.g., PyTorch/Transformers entail Deep Learning and Machine Learning).
Python retains strict source verification and tone enforcement.
"""
from __future__ import annotations

import re
from functools import lru_cache

from .text_utils import normalize_whitespace

TECHNICAL_ENTAILMENTS: dict[str, list[str]] = {
    # AI / ML / Data Science
    "machine learning": [
        "scikit-learn", "sklearn", "xgboost", "lightgbm", "catboost",
        "random forest", "gradient boosting", "pytorch", "tensorflow",
        "keras", "ml engineer", "ml models", "ml pipelines", "ml algorithms",
        "supervised learning", "unsupervised learning", "linear regression",
        "logistic regression", "decision trees", "k-means", "pca",
        "model training", "model evaluation", "hyperparameter tuning",
        "hugging face", "transformers", "deep learning", "neural networks",
    ],
    "deep learning": [
        "pytorch", "tensorflow", "keras", "neural networks", "neural network",
        "deep neural networks", "dnn", "cnn", "convolutional neural network",
        "rnn", "recurrent neural network", "lstm", "transformer", "transformers",
        "hugging face", "huggingface", "bert", "gpt", "diffusion models",
        "large language model", "large language models", "llm", "llms",
        "computer vision", "backpropagation", "cuda", "torch", "vision transformer",
    ],
    "natural language processing": [
        "nlp", "transformers", "hugging face", "huggingface", "bert",
        "spacy", "nltk", "named entity recognition", "ner", "text classification",
        "tokenization", "word2vec", "sentiment analysis", "language models",
        "llm", "llms", "large language models", "question answering", "prompt engineering",
    ],
    "artificial intelligence": [
        "machine learning", "deep learning", "nlp", "computer vision",
        "reinforcement learning", "neural networks", "llm", "llms", "ai",
    ],
    "computer vision": [
        "opencv", "cnn", "convolutional neural network", "image classification",
        "object detection", "yolo", "semantic segmentation", "image processing",
        "vision transformer", "vit", "resnet",
    ],
    "large language models": [
        "llm", "llms", "large language model", "gpt", "claude", "llama", "mistral",
        "prompt engineering", "fine-tuning", "rag", "retrieval-augmented generation",
        "langchain", "llamaindex", "dspy", "haystack", "vector database",
    ],
    "reinforcement learning": [
        "q-learning", "dqn", "ppo", "policy gradient", "actor-critic", "gymnasium", "openai gym",
    ],
    "data science": [
        "pandas", "numpy", "scipy", "scikit-learn", "matplotlib", "seaborn",
        "data analysis", "exploratory data analysis", "statistical modeling",
        "machine learning", "jupyter",
    ],

    # Cloud & DevOps
    "cloud computing": [
        "aws", "amazon web services", "azure", "microsoft azure", "gcp",
        "google cloud platform", "google cloud", "cloud infrastructure",
        "ec2", "s3", "lambda", "cloud run",
    ],
    "containerization": [
        "docker", "kubernetes", "k8s", "podman", "containerd", "docker compose",
        "helm", "containerized",
    ],
    "ci/cd": [
        "github actions", "gitlab ci", "jenkins", "circleci", "argo cd",
        "continuous integration", "continuous deployment", "continuous delivery",
    ],
    "infrastructure as code": [
        "terraform", "cloudformation", "ansible", "pulumi", "bicep",
    ],

    # Databases
    "relational database": [
        "postgresql", "postgres", "mysql", "mariadb", "oracle db", "sql server",
        "sqlite", "relational databases", "sql",
    ],
    "relational databases": [
        "postgresql", "postgres", "mysql", "mariadb", "oracle db", "sql server",
        "sqlite", "sql",
    ],
    "nosql": [
        "mongodb", "cassandra", "dynamodb", "redis", "couchbase", "couchdb",
        "neo4j", "elasticsearch", "opensearch",
    ],

    # Web Development
    "frontend development": [
        "react", "vue", "angular", "svelte", "next.js", "nuxt", "html", "css",
        "javascript", "typescript", "tailwind", "front-end",
    ],
    "backend development": [
        "django", "fastapi", "flask", "node.js", "express", "spring boot",
        "ruby on rails", "asp.net", "back-end", "rest api", "graphql",
    ],
}


@lru_cache(maxsize=128)
def get_technical_entailment_terms(req_name: str) -> list[str]:
    """Retrieve technical terms that strictly entail the requirement name."""
    clean = normalize_whitespace(req_name).casefold()
    clean = re.sub(r"\s*\([^)]*\)", "", clean).strip()
    if clean in TECHNICAL_ENTAILMENTS:
        return TECHNICAL_ENTAILMENTS[clean]
    for key, terms in TECHNICAL_ENTAILMENTS.items():
        if key == clean or key in clean:
            return terms
    return []
