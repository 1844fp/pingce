"""Fixed contracts for controlled dependency observation, not whole-agent audit."""
def template():
    cases=[]
    for name,checks in [('references',{'completed':True,'error':None,'search_calls':1,'model_calls':0}),('search_error',{'completed':False,'error':'search.injected','search_calls':1,'model_calls':0}),('cancelled',{'completed':False,'unblocked_calls':0}),('missing_material',{'completed':False,'error':'workflow.requirements','search_calls':0,'model_calls':0})]:
        cases.append({'id':'observed-'+name,'input':{'operation':'observed_'+name},'expected':checks,'checks':[{'field':k,'equals':v} for k,v in checks.items()],'evaluation':'yanxu-writing-v1','tags':['controlled-dependency-observation','synthetic-dependencies']})
    return {'name':'受控依赖行为观察','snapshot':'observed-workflow-v1','cases':cases}
