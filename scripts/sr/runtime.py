"""Runtime Engine: bounded, indexed context; the host model generates the reply."""
import json
import re
from datetime import date, datetime, timedelta, timezone
from . import __version__
from .integrity import Error, STYLE_DEFAULTS, canonical, sha, validate_configuration
from .memory import DIMENSIONS, UNCLASSIFIED, STYLE_DIMENSIONS, Memory, claim_dimension, claim_label
from .knowledge import BUNDLE_REASONS, SHIPPED_RULES, TOPIC_RULE_LIMIT, Knowledge, TOPICS
from .voice import describe_switches

CONTEXT_BUDGET = 64 * 1024
CONTEXT_CACHE_FORMAT = 8

class Runtime:
    def __init__(self, store):
        self.s=store

    def context(self, identifier, topic='daily', mode=None, custom=None, as_of=None):
        try:
            self.s.db.execute('BEGIN IMMEDIATE')
            result=self._context(identifier,topic,mode,custom)
            self._dated_context(result,as_of)
            self._group_claims(result)
            if len(self._context_payload(result).encode('utf-8')) > CONTEXT_BUDGET:
                result = self.overflow_context(result)
            self.s.db.execute('COMMIT')
            return result
        except Exception:
            if self.s.db.in_transaction:self.s.db.execute('ROLLBACK')
            raise

    @staticmethod
    def _dated_context(result, as_of=None):
        try:today=date.fromisoformat(as_of) if as_of is not None else datetime.now(timezone.utc).date()
        except (ValueError,TypeError):raise Error('as_of must be an ISO calendar date') from None
        for key in ('profile','user_profile'):
            for claim in result.get(key,{}).get('claims',[]):
                content=claim['content']
                explicit=re.search(r'(?:有效至|截至)\s*(\d{4}-\d{2}-\d{2})',content)
                relative=re.search(r'今天|今日|这周|本周|最近|近期|暂时|近日|这几天|这两天|目前|现在|今晚|今早|昨天|昨日|明天|后天|上周|下周|周末|本月|这个月|下个月|今年|明年|本季度|下季度',content)
                if not explicit and not relative:continue
                temporal={'state':'context_check','needs_reconfirmation':True,
                          'date_basis':'explicit_content' if explicit else 'record_update_not_message_time',
                          'instruction':'Historical statement: verify current applicability, never assume a changed boundary or permission.'}
                try:
                    anchor=datetime.fromisoformat(claim['updated_at']).date()
                    until=date.fromisoformat(explicit[1]) if explicit else None
                    if not explicit and relative[0] in {'今天','今日'}:until=anchor
                    if not explicit and relative[0] in {'这周','本周'}:until=anchor+timedelta(days=6-anchor.weekday())
                    if until is not None:
                        temporal.update(valid_through=until.isoformat(),
                                        state='expired' if today>until else ('within_scope' if explicit else 'context_check'),
                                        needs_reconfirmation=(today>until or not explicit))
                except (ValueError,TypeError):pass
                if (claim['dimension'] == '边界' or
                        (claim['reason'] == 'boundary' and claim_dimension(content) == UNCLASSIFIED)):
                    temporal['boundary_requires_explicit_change'] = True
                claim['temporal']=temporal

    @staticmethod
    def _group_claims(result):
        for key in ('profile', 'user_profile'):
            if key not in result:
                continue
            profile = result[key]
            groups = {dimension: [] for dimension in (*DIMENSIONS, UNCLASSIFIED)}
            for claim in profile['claims']:
                groups[claim['dimension']].append(claim['id'])
            # Keep one copy of each claim and preserve the field order in JSON.
            profile['claim_groups'] = [{'dimension': dimension, 'claim_ids': claim_ids}
                                       for dimension, claim_ids in groups.items()]

    @staticmethod
    def _card_notice(result):
        return {key: True for key in ('theory_update_available',) if result.get(key)}

    @classmethod
    def overflow_context(cls, result):
        return {'path': 'STANDARD', 'reason': 'dated context exceeds budget; consolidate without dropping boundaries',
                'profile_loaded': False, 'needs_profile_consolidation': True, **cls._card_notice(result)}

    @staticmethod
    def _context_payload(result):
        payload = canonical(result)
        suggestion = result.get('last_suggestion')
        if suggestion and 'versions' in suggestion and len(payload.encode('utf-8')) > CONTEXT_BUDGET:
            # The host can fetch all versions by this source ID within the current person's scope.
            result['last_suggestion'] = {key: value for key, value in suggestion.items() if key != 'versions'}
            result['last_suggestion']['suggestion_versions_omitted'] = True
            payload = canonical(result)
        return payload

    def status(self, identifier=None):
        """Settings inspection is separate from reply generation and raw-memory retrieval."""
        try:
            self.s.db.execute('BEGIN')
            if identifier is not None and not self.s.query('SELECT id FROM people WHERE id=?',(identifier,)):
                return {'needs_identity':True,'profile_loaded':False}
            config={};origins={};revisions={}
            personas = {}
            global_config=self.s.get_config('global')
            for scope in dict.fromkeys(['global','SELF']+([identifier] if identifier else [])):
                stored=global_config if scope=='global' else self.s.get_config(scope)
                values={key:value for key,value in stored.items() if key not in STYLE_DEFAULTS and key not in {'style_tuning', 'style_tuning_explicit'}}
                if 'persona' in values:
                    personas[scope] = {'text': values.pop('persona'), 'source': scope}
                config.update(values)
                origins.update({key:scope for key in values})
                revisions[scope]=self.s.revision('config:'+scope)
            memory=Memory(self.s)
            switches = memory.style_switches(global_config)
            learning, notice = describe_switches(switches)
            result={'person_id':identifier,'config':config,'origins':origins,'config_revisions':revisions,
                    'extensions':{'apply':config.get('extension_enabled',False),'propose':config.get('extension_generate',False)},
                    '说话风格': {'学习': '已' + learning,
                               '首次提示': '已开启（' + notice + '）' if switches['style_learning_notice'] else notice},
                    'inspection_only':True,
                    'theory_update_available':Knowledge(self.s).bundled_update_available(),
                    'personas': {'global': personas.get('SELF'),
                                 'person': personas.get(identifier) if identifier != 'SELF' else None}}
            if identifier:
                profile=memory.profile(identifier)
                result['profile']=profile
                count=len(profile['claims'])
                result['profile_capacity']={'used':count,'limit':48,'maintenance_recommended':count>=40}
            return result
        finally:
            if self.s.db.in_transaction:self.s.db.execute('ROLLBACK')

    def _context(self, identifier, topic='daily', mode=None, custom=None):
        if topic not in TOPICS: raise Error('unknown topic; choose daily, invite, boundary, conflict, uncertainty, review or general')
        custom={} if custom is None else custom
        if not isinstance(custom,dict):raise Error('custom must be a JSON object')
        validate_configuration(custom)
        if mode in {'learn','import','audit','migrate','archive','extend'}:
            return {'path':'DEEP','generation':'host model required','extension_default':False}
        if mode not in {None,'reply','analysis','review'}: raise Error('unknown output mode')
        people=self.s.query('SELECT id FROM people WHERE id=?',(identifier,))
        if not people:
            return {'path':'STANDARD','needs_identity':True,'profile_loaded':False,
                    'instruction':'Ask only the necessary identity question; do not combine similar aliases.'}
        scopes=['person:SELF','person:'+identifier,'config:global','config:SELF','config:'+identifier,
                'extension:global','extension:'+identifier,'core']
        placeholders=','.join('?' for _ in scopes)
        revisions=self.s.query('SELECT scope,value FROM revisions WHERE scope IN ('+placeholders+') ORDER BY scope',scopes)
        core_version=Knowledge(self.s).version()
        fingerprint=sha(canonical([__version__,CONTEXT_CACHE_FORMAT,identifier,topic,revisions,core_version]))
        cached=self.s.query('SELECT fingerprint,payload FROM cache WHERE person_id=? AND topic=?',(identifier,topic))
        result=json.loads(cached[0]['payload']) if cached and cached[0]['fingerprint']==fingerprint else {}
        previous_suggestion = result.get('last_suggestion')
        hit = (result.get('person_id') == identifier and result.get('profile', {}).get('person_id') == identifier
               and 'last_suggestion' in result and 'card_feedback_summary' in result
               and 'voice_style' in result
               and (previous_suggestion is None or 'versions' in previous_suggestion
                    or previous_suggestion.get('suggestion_versions_omitted') is True)
               and all('category' in item for item in result['card_feedback_summary']))
        if not hit:
            memory=Memory(self.s)
            profile=memory.profile(identifier)
            own=self.s.query('SELECT 1 FROM people WHERE id=?',('SELF',))
            user_profile=memory.profile('SELF') if own and identifier!='SELF' else {'claims':[]}
            feedback = {'last_suggestion': memory.last_suggestion(identifier),
                        'card_feedback_summary': memory.card_feedback_summary(identifier, profile['claims'])}
            for view in (profile, user_profile):
                view['claims'] = [claim for claim in view['claims'] if claim['status'] in {'active','pending'}
                                  and claim_label(claim['content']) not in STYLE_DIMENSIONS
                                  and (claim['dimension'] != '对方说话风格' or claim['status'] == 'active')]
            state = self.s.query(
                "SELECT (SELECT data FROM config WHERE scope='global') AS configuration, "
                "(SELECT CASE WHEN digest LIKE 'bubbles:%' THEN "
                "COALESCE(json_extract(content,'$.bubbles[#-1].chat_id'),event_group) "
                "ELSE event_group END FROM sources WHERE person_id=? AND kind='chat' "
                "AND sent=1 AND digest NOT LIKE 'bubbles:import:%' ORDER BY rowid DESC LIMIT 1) AS chat_id, "
                + SHIPPED_RULES + " AS shipped", (identifier, *BUNDLE_REASONS))[0]
            global_config = json.loads(state['configuration']) if state['configuration'] else {}
            person_config = self.s.get_config(identifier) if identifier != 'SELF' else {}
            feedback['chat_id'] = state['chat_id']
            feedback['voice_style'] = memory.voice_style(identifier, global_config=global_config,
                                                         person_config=person_config)
            cfg={}
            self_config = self.s.get_config('SELF')
            feedback['personas'] = {
                'global': {'text': self_config['persona'], 'source': 'SELF'} if self_config.get('persona') else None,
                'person': {'text': person_config['persona'], 'source': identifier} if person_config.get('persona') else None,
            }
            for scoped_config in (global_config, self_config):
                cfg.update({key:value for key,value in scoped_config.items()
                            if key not in STYLE_DEFAULTS and key not in {'style_tuning', 'style_tuning_explicit', 'persona'}})
            cfg.update({key:value for key,value in person_config.items() if key not in STYLE_DEFAULTS and key not in {'style_tuning', 'style_tuning_explicit', 'persona'}})
            if Knowledge(self.s).bundled_update_available(state['shipped']):
                feedback['theory_update_available'] = True
            rows=self.s.query('SELECT data FROM core_rules WHERE version=? AND topic IN (?,?) ORDER BY CASE topic WHEN ? THEN 0 ELSE 1 END,id LIMIT ?',
                              (core_version,topic,'general',topic,TOPIC_RULE_LIMIT+1))
            if len(rows)>TOPIC_RULE_LIMIT:
                return {'path':'STANDARD','person_id':identifier,'profile':profile,'user_profile':user_profile,
                        'config':dict(cfg,**custom),'core_version':core_version,'profile_loaded':True,
                        'needs_theory_consolidation':True,'topic':topic,'minimum_matching_rules':TOPIC_RULE_LIMIT+1,
                        'theory_applied':False,'reason':'relevant theory exceeds the FAST budget; review or consolidate this topic without silently omitting approved rules',
                        **feedback}
            theory=[json.loads(r['data']) for r in rows]
            # Keep only compact decision data and the current person's latest suggestion.
            result={'path':'FAST','person_id':identifier,'profile':profile,'user_profile':user_profile,'config':cfg,
                    'core_version':core_version,'theory':theory,'extensions':[],'generation':'host model required',
                    **feedback}
            payload = self._context_payload(result)
            if len(payload.encode('utf-8')) > CONTEXT_BUDGET:
                return {'path':'STANDARD','reason':'compact context exceeds budget; consolidate without dropping boundaries','profile_loaded':False,**self._card_notice(result)}
            self.s.db.execute('INSERT OR REPLACE INTO cache VALUES(?,?,?,?)',(identifier,topic,fingerprint,payload))
        # Query active branches only when allowed. One-turn flags cannot bypass branch review.
        cfg=dict(result['config']);cfg.update(custom)
        mode=mode or cfg.get('output_mode','reply')
        if cfg.get('extension_enabled') is True:
            rows=self.s.query("SELECT id,scope,version,data FROM extensions WHERE scope IN (?,?) AND state='active' ORDER BY id LIMIT 32",('global',identifier))
            result['extensions'] = []
            for row in rows:
                data = json.loads(row['data'])
                if data['state'] == 'active':
                    result['extensions'].append(dict(id=row['id'], scope=row['scope'], version=row['version'], **data))
        result['config']=cfg
        if (custom or result['extensions']) and len(self._context_payload(result).encode('utf-8')) > CONTEXT_BUDGET:
            return {'path':'STANDARD','reason':'context exceeds budget; consolidate approved branches without dropping boundaries','profile_loaded':False,**self._card_notice(result)}
        result['path']='FAST' if mode=='reply' else 'STANDARD'
        result['output_mode']=mode
        result['cache_hit']=hit
        result['priority']='facts and latest user intent > current instruction > person rules > global configuration > profile and approved branches > core'
        return result

    @staticmethod
    def check_reply(reply, config):
        errors=[]
        if not isinstance(reply,str) or not reply.strip(): return ['empty reply']
        if '\n' in reply.strip(): errors.append('expected one sendable reply')
        if len(reply)>config.get('max_chars',2000): errors.append('length exceeds preference')
        if any(word.casefold() in reply.casefold() for word in config.get('avoid',[])): errors.append('forbidden expression')
        return errors

def degraded_context(reason='private storage unavailable'):
    return {'path':'STANDARD','degraded':True,'profile_loaded':False,'reason':reason,
            'instruction':'State the missing requested capability; use only current supplied facts, never claim memory was read or saved.'}
