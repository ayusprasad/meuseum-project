"""Single-threaded int8 cross-encoder for provisional answer relevance."""
from pathlib import Path

class OnnxRelevance:
    def __init__(self,data):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        root=Path(data)/'models'/'hub'/'models--cross-encoder--ms-marco-MiniLM-L6-v2'/'snapshots'
        snapshots=sorted((p for p in root.iterdir() if (p/'onnx'/'model_quint8_avx2.onnx').exists() and (p/'tokenizer.json').exists()),key=lambda p:p.name)
        if not snapshots:raise FileNotFoundError('int8 relevance model not cached')
        path=snapshots[-1];options=ort.SessionOptions();options.intra_op_num_threads=1;options.inter_op_num_threads=1
        self.session=ort.InferenceSession(str(path/'onnx'/'model_quint8_avx2.onnx'),sess_options=options,providers=['CPUExecutionProvider'])
        self.names={i.name for i in self.session.get_inputs()};self.tokenizer=Tokenizer.from_file(str(path/'tokenizer.json'))
        self.tokenizer.enable_truncation(max_length=256)

    def predict(self,pairs):
        import numpy as np
        results=[]
        for question,answer in pairs:
            token=self.tokenizer.encode(question,answer)
            values={'input_ids':token.ids,'attention_mask':token.attention_mask,'token_type_ids':token.type_ids}
            inputs={key:np.asarray([values[key]],dtype=np.int64) for key in self.names}
            results.append(float(self.session.run(None,inputs)[0].reshape(-1)[0]))
        return results
