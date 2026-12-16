"""纯 Python BM25（Okapi）倒排索引，支持按公司过滤。"""
import math
import pickle
from collections import Counter, defaultdict

from .tokenizer import tokenize


class BM25Index:
    def __init__(self, k1=1.5, b=0.75):
        self.k1 = k1
        self.b = b
        self.postings = defaultdict(list)  # term -> list[(doc_id, tf)]
        self.doc_len = []
        self.doc_company = []
        self.n_docs = 0
        self.avgdl = 1.0
        self.idf = {}

    def build(self, chunks):
        for doc_id, ch in enumerate(chunks):
            toks = tokenize(ch["text"])
            tf = Counter(toks)
            self.doc_len.append(len(toks))
            self.doc_company.append(ch["code"])
            for term, count in tf.items():
                self.postings[term].append((doc_id, count))
        self.n_docs = len(chunks)
        self.avgdl = sum(self.doc_len) / max(1, self.n_docs)
        n = self.n_docs
        for term, plist in self.postings.items():
            df = len(plist)
            self.idf[term] = math.log(1.0 + (n - df + 0.5) / (df + 0.5))

    def search(self, query, top_k=50, company_filter=None):
        """返回 [(doc_id, score)]，按分数降序。"""
        q_tokens = tokenize(query)
        scores = defaultdict(float)
        k1, b, avgdl = self.k1, self.b, self.avgdl
        for term in q_tokens:
            plist = self.postings.get(term)
            if not plist:
                continue
            idf = self.idf[term]
            for doc_id, tf in plist:
                if company_filter and self.doc_company[doc_id] not in company_filter:
                    continue
                dl = self.doc_len[doc_id]
                denom = tf + k1 * (1 - b + b * dl / avgdl)
                scores[doc_id] += idf * tf * (k1 + 1) / denom
        ranked = sorted(scores.items(), key=lambda x: (-x[1], x[0]))[:top_k]
        return ranked

    def save(self, path):
        data = {
            "k1": self.k1,
            "b": self.b,
            "postings": dict(self.postings),
            "doc_len": self.doc_len,
            "doc_company": self.doc_company,
            "n_docs": self.n_docs,
            "avgdl": self.avgdl,
            "idf": self.idf,
        }
        with open(path, "wb") as fh:
            pickle.dump(data, fh, protocol=pickle.HIGHEST_PROTOCOL)

    @classmethod
    def load(cls, path):
        with open(path, "rb") as fh:
            data = pickle.load(fh)
        obj = cls(k1=data["k1"], b=data["b"])
        obj.postings = defaultdict(list, data["postings"])
        obj.doc_len = data["doc_len"]
        obj.doc_company = data["doc_company"]
        obj.n_docs = data["n_docs"]
        obj.avgdl = data["avgdl"]
        obj.idf = data["idf"]
        return obj
