"""Derive loopback-only project-local Compose from hash-verified official v4.59.0."""
import hashlib
import json
from pathlib import Path
import yaml

ROOT=Path(__file__).resolve().parent
EXPECTED='170198856803ec03f44dcc06e23bd7b701ff912ec0cab7c41e5bf3062a438da7'


def prepare():
    raw=(ROOT/'compose.upstream.yaml').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=EXPECTED:raise ValueError('upstream source hash mismatch')
    config=yaml.safe_load(raw)
    services=config['services']
    for name,service in services.items():
        service['restart']='unless-stopped'
        service['ports']=[]
        service['volumes']=[v.replace(v.split(':')[0], './data/'+v.split(':')[0],1) for v in service.get('volumes',[])]
    services['langfuse-web']['image']='${LANGFUSE_WEB_IMAGE:?set verified 4.59.0 image digest}'
    services['langfuse-worker']['image']='${LANGFUSE_WORKER_IMAGE:?set verified 4.59.0 image digest}'
    services['langfuse-web']['ports']=['127.0.0.1:3300:3000']
    services['minio']['ports']=['127.0.0.1:3900:9000']
    # Remaining dependency images require operator-verified registry digests before start.
    for name in ('postgres','redis','minio','clickhouse'):
        services[name]['image']='${'+name.upper()+'_IMAGE:?set verified image digest}'
    for name in ('langfuse-web','langfuse-worker'):
        env=services[name]['environment']
        env.update(NEXTAUTH_URL='http://127.0.0.1:3300',TELEMETRY_ENABLED='false',
                   DATABASE_URL='${DATABASE_URL:?required}',SALT='${SALT:?required}',ENCRYPTION_KEY='${ENCRYPTION_KEY:?required}',
                   CLICKHOUSE_PASSWORD='${CLICKHOUSE_PASSWORD:?required}',REDIS_AUTH='${REDIS_AUTH:?required}')
        for key in list(env):
            if key.startswith('LANGFUSE_S3_') and key.endswith('_SECRET_ACCESS_KEY'):
                env[key]='${MINIO_ROOT_PASSWORD:?required}'
        # Official AWS_* entries are separate optional provider credentials,
        # not S3's explicit MinIO credentials. This local deployment has none.
        for key in ('AWS_ACCESS_KEY_ID','AWS_SECRET_ACCESS_KEY','AWS_SESSION_TOKEN','AWS_PROFILE','LANGFUSE_AI_FEATURES_AWS_PROFILE'):
            env[key]=''
    services['langfuse-web']['environment']['NEXTAUTH_SECRET']='${NEXTAUTH_SECRET:?required}'
    services['langfuse-web']['environment']['LANGFUSE_S3_MEDIA_UPLOAD_ENDPOINT']='http://127.0.0.1:3900'
    services['minio']['environment']['MINIO_ROOT_PASSWORD']='${MINIO_ROOT_PASSWORD:?required}'
    services['postgres']['environment']['POSTGRES_PASSWORD']='${POSTGRES_PASSWORD:?required}'
    services['clickhouse']['environment']['CLICKHOUSE_PASSWORD']='${CLICKHOUSE_PASSWORD:?required}'
    services['redis']['command']='--requirepass ${REDIS_AUTH:?required} --maxmemory-policy noeviction'
    config.pop('volumes',None)
    (ROOT/'compose.local.yaml').write_text(yaml.safe_dump(config,sort_keys=False),encoding='utf8')
    (ROOT/'source-lock.json').write_text(json.dumps({'url':'https://raw.githubusercontent.com/langfuse/langfuse/v4.59.0/docker-compose.yml','tag':'v4.59.0','commit':'3aa29f7b41e3e007ab1efd2856ffca50ee7a9006','sha256':EXPECTED,'server_version':'4.59.0','sdk_version':'5.2.0','runtime_verified':False},indent=2),encoding='utf8')
    return config


if __name__=='__main__':prepare()
