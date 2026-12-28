"""Optional native offline metrics. No fallback scores impersonate installed SDKs."""
from importlib.metadata import version, PackageNotFoundError
import os
import asyncio


def status():
    result={}
    for name in ('deepeval','ragas'):
        try:result[name]={'status':'AVAILABLE_UNVERIFIED','version':version(name)}
        except PackageNotFoundError:result[name]={'status':'NOT_INSTALLED','version':None}
    return result


def evaluate(engine, sample):
    if engine not in ('deepeval','ragas'):raise ValueError('unsupported evaluator')
    result={'engine':engine,**status()[engine],'score':None,'model_calls':0,
            'evidence_mode':'synthetic','real_quality_validated':False}
    if sample.get('available_tools') is not None or sample.get('judge_model'):
        return {**result,'status':'MODEL_JUDGE_DISABLED'}
    if result['status']=='NOT_INSTALLED':return result
    # Disable vendor telemetry before optional imports. No remote evaluate runner.
    os.environ['DEEPEVAL_TELEMETRY_OPT_OUT']='YES'
    os.environ['RAGAS_DO_NOT_TRACK']='true'
    try:
        if engine=='deepeval':
            from deepeval.metrics import ToolCorrectnessMetric
            from deepeval.test_case import LLMTestCase, ToolCall
            from deepeval.models import DeepEvalBaseLLM
            class DisabledJudge(DeepEvalBaseLLM):
                def load_model(self):return self
                def get_model_name(self):return 'disabled-offline-judge'
                def generate(self,*args,**kwargs):raise RuntimeError('model judge disabled')
                async def a_generate(self,*args,**kwargs):raise RuntimeError('model judge disabled')
            called=sample['tools_called'];expected=sample['expected_tools']
            if not expected:return {**result,'status':'NOT_APPLICABLE'}
            case=LLMTestCase(input='offline tool contract',actual_output='offline',
                tools_called=[ToolCall(name=n) for n in called],expected_tools=[ToolCall(name=n) for n in expected])
            metric=ToolCorrectnessMetric(should_exact_match=True,model=DisabledJudge(),
                                         eval_mode='llm',async_mode=False)
            metric.measure(case,_show_indicator=False);score=metric.score
        else:
            from ragas.dataset_schema import SingleTurnSample
            from ragas.metrics import IDBasedContextRecall
            references=sample['reference_context_ids']
            if not references:return {**result,'status':'NOT_APPLICABLE'}
            case=SingleTurnSample(retrieved_context_ids=sample['retrieved_context_ids'],reference_context_ids=references)
            score=asyncio.run(IDBasedContextRecall().single_turn_ascore(case))
        return {**result,'status':'MEASURED_NATIVE','score':float(score)}
    except Exception as exc:
        return {**result,'status':'ADAPTER_ERROR','error_class':type(exc).__name__}
