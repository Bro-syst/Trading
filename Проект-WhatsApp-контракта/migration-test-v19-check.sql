SET search_path TO wa_proto_fixture;
INSERT INTO chats(id,name) VALUES(1,'synthetic telegram'),(2,'synthetic wa');
INSERT INTO messages VALUES(1,1,'2026-11-26'),(2,2,'2026-11-26'),(3,2,'2026-11-26');
-- A legacy-shaped insertion uses no new columns, preserves its namespace and request.
INSERT INTO s1_source_observation(id,archive_namespace,telegram_chat_id,telegram_message_id) VALUES('00000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002','-10001','42');
INSERT INTO s1_source_event(event_id,source_version_id,observation_id,message_id,archive_namespace,update_id,revision,current_state,original_request,original_result,registration_fingerprint) VALUES('00000000-0000-4000-8000-000000000003','00000000-0000-4000-8000-000000000004','00000000-0000-4000-8000-000000000001',1,'00000000-0000-4000-8000-000000000002','7',1,'yes','legacy request','legacy result','legacy fingerprint');
INSERT INTO s1_source_observation(id,archive_namespace,platform,wa_session_id,wa_chat_id,wa_message_id) VALUES('10000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002','whatsapp','synthetic','123@g.us','opaque');
BEGIN;
INSERT INTO s1_wa_event_identity VALUES('00000000-0000-4000-8000-000000000002','synthetic',repeat('a',64),'version',convert_to('{"т":"ёж"}','UTF8'),encode(sha256(convert_to('{"т":"ёж"}','UTF8')),'hex'),convert_to('{"result":"готово"}','UTF8'));
INSERT INTO s1_source_event(event_id,source_version_id,observation_id,message_id,archive_namespace,revision,current_state,original_request,original_result,registration_fingerprint,platform,wa_session_id,wa_event_key,wa_event_kind) VALUES('10000000-0000-4000-8000-000000000003','10000000-0000-4000-8000-000000000004','10000000-0000-4000-8000-000000000001',2,'00000000-0000-4000-8000-000000000002',1,'yes','{"т":"ёж"}','{"result":"готово"}',encode(sha256(convert_to('{"т":"ёж"}','UTF8')),'hex'),'whatsapp','synthetic',repeat('a',64),'version');
COMMIT;
BEGIN;
INSERT INTO s1_wa_event_identity VALUES('00000000-0000-4000-8000-000000000002','synthetic',repeat('c',64),'revocation','request'::bytea,encode(sha256('request'::bytea),'hex'),'result'::bytea);
INSERT INTO s1_wa_revocation(event_id,archive_namespace,wa_session_id,wa_event_key,observation_id,target_source_version_id,observation_state_revision,received_at) VALUES('10000000-0000-4000-8000-000000000005','00000000-0000-4000-8000-000000000002','synthetic',repeat('c',64),'10000000-0000-4000-8000-000000000001','10000000-0000-4000-8000-000000000004',2,now());
COMMIT;
DO $$
DECLARE wrong_field TEXT;
BEGIN
 IF NOT EXISTS(SELECT 1 FROM s1_source_event WHERE update_id='7' AND platform='telegram' AND original_request='legacy request' AND original_result='legacy result') THEN RAISE EXCEPTION 'legacy changed'; END IF;
 BEGIN INSERT INTO s1_source_observation(id,archive_namespace,platform,wa_session_id,wa_chat_id,wa_message_id) VALUES('20000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002','whatsapp',NULL,'123@g.us','opaque2'); RAISE EXCEPTION 'accepted null session'; EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN INSERT INTO s1_wa_revocation(event_id,archive_namespace,wa_session_id,wa_event_key,observation_id,target_source_version_id,observation_state_revision,received_at) VALUES('20000000-0000-4000-8000-000000000002','00000000-0000-4000-8000-000000000002','synthetic',repeat('a',64),'10000000-0000-4000-8000-000000000001','10000000-0000-4000-8000-000000000004',2,now()); RAISE EXCEPTION 'accepted version identity as revocation'; EXCEPTION WHEN foreign_key_violation THEN NULL; END;
 BEGIN INSERT INTO s1_wa_revocation(event_id,archive_namespace,wa_session_id,wa_event_key,observation_id,target_source_version_id,observation_state_revision,received_at) VALUES('00000000-0000-4000-8000-000000000003','00000000-0000-4000-8000-000000000002','synthetic',repeat('c',64),'10000000-0000-4000-8000-000000000001','10000000-0000-4000-8000-000000000004',2,now()); RAISE EXCEPTION 'accepted reused event id'; EXCEPTION WHEN unique_violation THEN NULL; END;
 BEGIN UPDATE s1_source_event SET wa_session_id='other' WHERE event_id='10000000-0000-4000-8000-000000000003'; RAISE EXCEPTION 'accepted foreign session'; EXCEPTION WHEN foreign_key_violation OR check_violation THEN NULL; END;

 -- Legacy current-state updates are permitted; evidence, identifiers and dates aren't.
 UPDATE s1_source_event SET current_state='no' WHERE update_id='7';
 UPDATE s1_source_event SET current_state='yes' WHERE update_id='7';
 BEGIN UPDATE s1_source_event SET original_request='tampered' WHERE update_id='7'; RAISE EXCEPTION 'accepted event change'; EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN DELETE FROM s1_source_event WHERE update_id='7'; RAISE EXCEPTION 'accepted event deletion'; EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN UPDATE s1_wa_revocation SET received_at=now() WHERE event_id='10000000-0000-4000-8000-000000000005'; RAISE EXCEPTION 'accepted revoke change'; EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN DELETE FROM s1_wa_event_identity WHERE wa_event_key=repeat('a',64); RAISE EXCEPTION 'accepted identity deletion'; EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN UPDATE s1_source_observation SET wa_chat_id='other' WHERE platform='whatsapp'; RAISE EXCEPTION 'accepted observation change'; EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN INSERT INTO s1_wa_event_identity VALUES('00000000-0000-4000-8000-000000000002','synthetic',repeat('e',64),'version','request'::bytea,repeat('0',64),'result'::bytea); RAISE EXCEPTION 'accepted wrong bytes hash'; EXCEPTION WHEN check_violation THEN NULL; END;
 -- Force the initially deferred child checks in a savepoint and roll that savepoint back.
 BEGIN INSERT INTO s1_wa_event_identity VALUES('00000000-0000-4000-8000-000000000002','synthetic',repeat('f',64),'version','request'::bytea,encode(sha256('request'::bytea),'hex'),'result'::bytea); SET CONSTRAINTS ALL IMMEDIATE; RAISE EXCEPTION 'accepted orphan identity'; EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN INSERT INTO s1_prototype_event_id VALUES('20000000-0000-4000-8000-000000000099','version'); SET CONSTRAINTS ALL IMMEDIATE; RAISE EXCEPTION 'accepted orphan global id'; EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN DELETE FROM s1_prototype_event_id WHERE event_id='00000000-0000-4000-8000-000000000003'; RAISE EXCEPTION 'accepted id deletion'; EXCEPTION WHEN check_violation THEN NULL; END;

 FOR wrong_field IN SELECT unnest(ARRAY['request','result','fingerprint']) LOOP
  BEGIN
   INSERT INTO s1_wa_event_identity VALUES('00000000-0000-4000-8000-000000000002','synthetic',repeat('7',64),'version',convert_to('{"т":"ёж"}','UTF8'),encode(sha256(convert_to('{"т":"ёж"}','UTF8')),'hex'),convert_to('{"result":"готово"}','UTF8'));
   INSERT INTO s1_source_event(event_id,source_version_id,observation_id,message_id,archive_namespace,revision,current_state,original_request,original_result,registration_fingerprint,platform,wa_session_id,wa_event_key,wa_event_kind)
   VALUES('30000000-0000-4000-8000-000000000003','30000000-0000-4000-8000-000000000004','10000000-0000-4000-8000-000000000001',3,'00000000-0000-4000-8000-000000000002',2,'yes',
      CASE WHEN wrong_field='request' THEN '{"т":"иное"}' ELSE '{"т":"ёж"}' END,
      CASE WHEN wrong_field='result' THEN '{"result":"иное"}' ELSE '{"result":"готово"}' END,
      CASE WHEN wrong_field='fingerprint' THEN repeat('0',64) ELSE encode(sha256(convert_to('{"т":"ёж"}','UTF8')),'hex') END,
      'whatsapp','synthetic',repeat('7',64),'version');
   SET CONSTRAINTS ALL IMMEDIATE;
   RAISE EXCEPTION 'accepted mismatched %', wrong_field;
  EXCEPTION WHEN check_violation THEN NULL;
  END;
 END LOOP;
 IF (SELECT count(*) FROM s1_prototype_event_id)<>3 THEN RAISE EXCEPTION 'registry unexpected'; END IF;
END $$;
SELECT 'synthetic constraints passed' AS result;
