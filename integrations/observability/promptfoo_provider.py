"""Fixed local contract provider; deliberately never invokes a model."""
import json


def call_api(prompt, options, context):
    names=context.get('vars',{}).get('tools_called',[])
    if not isinstance(names,list) or any(not isinstance(n,str) for n in names):
        return {'error':'invalid tool list'}
    return {'output':json.dumps({'tools_called':names,'evidence_mode':'synthetic','model_calls':0},sort_keys=True)}
