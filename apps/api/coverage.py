"""A completed status is insufficient without every expected case/repetition exactly once."""
def complete(spec,results):
    try:
        repetitions=spec['repetitions'];cases=spec['dataset']['cases']
        if type(repetitions) is not int or repetitions<1 or not cases:return False
        expected={(case['id'],index) for case in cases for index in range(repetitions)}
        if len(expected)!=len(cases)*repetitions:return False
        if any(not isinstance(row.get('case_id'),str) or type(row.get('repetition')) is not int or row.get('status') not in ('PASS','FAIL','ERROR','NEEDS_REVIEW') for row in results):return False
        actual={(row['case_id'],row['repetition']) for row in results}
        return actual==expected and len(results)==len(expected)
    except (KeyError,TypeError):return False
