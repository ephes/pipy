BEGIN TRANSACTION;
CREATE TABLE conversations (
            id INTEGER PRIMARY KEY,
            owner_conversation_id INTEGER,
            owner_task_id INTEGER,
            record BLOB NOT NULL
        ) STRICT;
INSERT INTO "conversations" VALUES(3,NULL,NULL,CAST('{"id":3}' AS BLOB));
CREATE TABLE document_revisions (
            document_id INTEGER NOT NULL,
            seq INTEGER NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('base', 'delta')),
            version BLOB NOT NULL,
            content BLOB NOT NULL,
            PRIMARY KEY (document_id, seq)
        ) STRICT;
INSERT INTO "document_revisions" VALUES(2,1,'base',CAST('1' AS BLOB),CAST('{"version":1,"path":"@ROOT@/product.sqlite","workspace":"@ROOT@","conversation":3,"selection":["openai","gpt-test","openai-completions"],"tools":{"family":"model_tool","version":1,"workspace":"@ROOT@","tools":{"keyed":{"descriptor":{"implementation":"test.job","revision":"1","schema":{"type":"object","properties":{"x":{"type":"integer"}}},"schema_mode":"strict","output_schema":null,"execution_mode":null,"replay":"safe"},"advertised":{"codec_version":1,"nodes":[{"tag":"ToolDefinition","children":[1,2,3,8],"keys":["name","description","input_schema","schema_mode"]},{"tag":"string","value":"6b65796564"},{"tag":"string","value":"6b65796564"},{"tag":"mapping","children":[4,5],"keys":["74797065","70726f70657274696573"]},{"tag":"string","value":"6f626a656374"},{"tag":"mapping","children":[6],"keys":["78"]},{"tag":"mapping","children":[7],"keys":["74797065"]},{"tag":"string","value":"696e7465676572"},{"tag":"string","value":"737472696374"}]},"supported":true}}},"template":{"codec_version":1,"nodes":[{"tag":"AgentProviderRequestSnapshot","children":[1,28],"keys":["request","advertised_tool_names"]},{"tag":"ProviderRequest","children":[2,3,4,5,6,7,8,9,10,11,21,22,23,24,25,26,27],"keys":["system_prompt","user_prompt","provider_name","model_id","cwd","provider_turn_index","provider_turn_label","tool_observation","messages","available_tools","attachments","provider_header_callback","session_id","cache_retention","system_messages","hidden_tool_names","undeclared_tool_names"]},{"tag":"string","value":""},{"tag":"string","value":""},{"tag":"string","value":"6f70656e6169"},{"tag":"string","value":"6770742d74657374"},{"tag":"path","value":"40524f4f5440"},{"tag":"scalar","value":0},{"tag":"string","value":"696e697469616c"},{"tag":"scalar","value":null},{"tag":"tuple","children":[]},{"tag":"tuple","children":[12]},{"tag":"ToolDefinition","children":[13,14,15,20],"keys":["name","description","input_schema","schema_mode"]},{"tag":"string","value":"6b65796564"},{"tag":"string","value":"6b65796564"},{"tag":"mapping","children":[16,17],"keys":["74797065","70726f70657274696573"]},{"tag":"string","value":"6f626a656374"},{"tag":"mapping","children":[18],"keys":["78"]},{"tag":"mapping","children":[19],"keys":["74797065"]},{"tag":"string","value":"696e7465676572"},{"tag":"string","value":"737472696374"},{"tag":"tuple","children":[]},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"tuple","children":[]},{"tag":"tuple","children":[]},{"tag":"tuple","children":[]},{"tag":"tuple","children":[29]},{"tag":"string","value":"6b65796564"}]},"initial_entry":null,"initial_generation":null}' AS BLOB));
INSERT INTO "document_revisions" VALUES(7,2,'base',CAST('1' AS BLOB),CAST('{"runId":5,"taskId":5,"first":4,"inputs":[6],"active":true}' AS BLOB));
INSERT INTO "document_revisions" VALUES(2,2,'delta',CAST('1' AS BLOB),CAST('[["s",["initial_entry"],4],["s",["initial_generation"],5],["s",["latest_generation"],5]]' AS BLOB));
INSERT INTO "document_revisions" VALUES(8,4,'base',CAST('1' AS BLOB),CAST('{}' AS BLOB));
INSERT INTO "document_revisions" VALUES(9,4,'base',CAST('1' AS BLOB),CAST('{"rounds":{}}' AS BLOB));
INSERT INTO "document_revisions" VALUES(10,4,'base',CAST('1' AS BLOB),CAST('{"sessionId":"8b0e823947eb42e6ae4a88388e8405af"}' AS BLOB));
INSERT INTO "document_revisions" VALUES(11,7,'base',CAST('1' AS BLOB),CAST('{"blocks":[]}' AS BLOB));
INSERT INTO "document_revisions" VALUES(12,8,'base',CAST('1' AS BLOB),CAST('{"identity":{"attempt":"7db2517aad0e4da5bec32446da515a28","request":"7e359862445a4157a4930a5f4ada6c49","cutoff":4},"request":{"codec_version":1,"nodes":[{"tag":"AgentProviderRequestSnapshot","children":[1,31],"keys":["request","advertised_tool_names"]},{"tag":"ProviderRequest","children":[2,3,4,5,6,7,8,9,10,14,24,25,26,27,28,29,30],"keys":["system_prompt","user_prompt","provider_name","model_id","cwd","provider_turn_index","provider_turn_label","tool_observation","messages","available_tools","attachments","provider_header_callback","session_id","cache_retention","system_messages","hidden_tool_names","undeclared_tool_names"]},{"tag":"string","value":""},{"tag":"string","value":"696e707574"},{"tag":"string","value":"6f70656e6169"},{"tag":"string","value":"6770742d74657374"},{"tag":"path","value":"40524f4f5440"},{"tag":"scalar","value":0},{"tag":"string","value":"696e697469616c"},{"tag":"scalar","value":null},{"tag":"tuple","children":[11]},{"tag":"AgentUserMessage","children":[12],"keys":["content"]},{"tag":"ProductContent","children":[13],"keys":["value"]},{"tag":"string","value":"696e707574"},{"tag":"tuple","children":[15]},{"tag":"ToolDefinition","children":[16,17,18,23],"keys":["name","description","input_schema","schema_mode"]},{"tag":"string","value":"6b65796564"},{"tag":"string","value":"6b65796564"},{"tag":"mapping","children":[19,20],"keys":["74797065","70726f70657274696573"]},{"tag":"string","value":"6f626a656374"},{"tag":"mapping","children":[21],"keys":["78"]},{"tag":"mapping","children":[22],"keys":["74797065"]},{"tag":"string","value":"696e7465676572"},{"tag":"string","value":"737472696374"},{"tag":"tuple","children":[]},{"tag":"scalar","value":null},{"tag":"string","value":"3862306538323339343765623432653661653461383833383865383430356166"},{"tag":"scalar","value":null},{"tag":"tuple","children":[]},{"tag":"tuple","children":[]},{"tag":"tuple","children":[]},{"tag":"tuple","children":[32]},{"tag":"string","value":"6b65796564"}]},"assistant":{"codec_version":1,"nodes":[{"tag":"AgentAssistantMessage","children":[1,3,10,11,12,26,27,28,29,30],"keys":["content","tool_calls","stop_reason","error_message","usage","provider","model","provider_thinking_level","blocks","api"]},{"tag":"ProductContent","children":[2],"keys":["value"]},{"tag":"string","value":"646f6e65"},{"tag":"tuple","children":[4]},{"tag":"AgentToolCall","children":[5,6,7,9],"keys":["provider_correlation_id","tool_name","arguments_json","thought_signature"]},{"tag":"string","value":"63616c6c3a30"},{"tag":"string","value":"6b65796564"},{"tag":"ProductContent","children":[8],"keys":["value"]},{"tag":"string","value":"207b202278223a202031207d20"},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"AgentMessageUsage","children":[13,14,15,16,17,18,24,25],"keys":["input","output","cache_read","cache_write","total_tokens","cost","reasoning","cache_write_1h"]},{"tag":"scalar","value":16},{"tag":"scalar","value":10},{"tag":"scalar","value":4},{"tag":"scalar","value":0},{"tag":"scalar","value":30},{"tag":"AgentUsageCost","children":[19,20,21,22,23],"keys":["input","output","cache_read","cache_write","total"]},{"tag":"scalar","value":0.0},{"tag":"scalar","value":0.0},{"tag":"scalar","value":0.0},{"tag":"scalar","value":0.0},{"tag":"scalar","value":0.0},{"tag":"scalar","value":3},{"tag":"scalar","value":null},{"tag":"string","value":"6f70656e6169"},{"tag":"string","value":"6770742d74657374"},{"tag":"scalar","value":null},{"tag":"tuple","children":[]},{"tag":"string","value":"6f70656e61692d636f6d706c6574696f6e73"}]}}' AS BLOB));
INSERT INTO "document_revisions" VALUES(13,9,'base',CAST('2' AS BLOB),CAST('{"models":{"openai/gpt-test":{"input":16,"output":10,"cacheRead":4,"cacheWrite":0,"totalTokens":30,"cost":{"input":0.0,"output":0.0,"cacheRead":0.0,"cacheWrite":0.0,"total":0.0},"reasoning":3}},"tools":{},"settlements":{"7e359862445a4157a4930a5f4ada6c49":14}}' AS BLOB));
INSERT INTO "document_revisions" VALUES(16,9,'base',CAST('1' AS BLOB),CAST('{"assistant":14,"tools":[15],"slots":[{"callId":"call:0","taskId":15}]}' AS BLOB));
INSERT INTO "document_revisions" VALUES(17,12,'base',CAST('1' AS BLOB),CAST('{"version":1,"call":{"kind":"model","assistant":14,"callId":"call:0"},"key":"pipy-tool-753b5e764c454648b6a297f114188546","attempts":1,"restarts":0,"output":"","details":{"present":false},"diagnostics":[],"droppedBytes":0,"droppedLines":0}' AS BLOB));
INSERT INTO "document_revisions" VALUES(19,13,'base',CAST('1' AS BLOB),CAST('{"items":[{"id":18,"mode":"followUp","content":"second"}]}' AS BLOB));
CREATE TABLE documents (
            id INTEGER PRIMARY KEY,
            kind TEXT NOT NULL,
            family INTEGER NOT NULL CHECK (family IN (0, 1)),
            key_value TEXT NOT NULL,
            scope_kind TEXT NOT NULL CHECK (scope_kind IN
                ('session', 'conversation', 'task')),
            owner_id INTEGER NOT NULL,
            created_at INTEGER NOT NULL,
            retired_at INTEGER,
            record BLOB NOT NULL
        ) STRICT;
INSERT INTO "documents" VALUES(2,'"pipy.product.binding"',0,'','session',0,1,NULL,CAST('{"id":2,"kind":"pipy.product.binding","scope":{"kind":"session"},"createdAt":1}' AS BLOB));
INSERT INTO "documents" VALUES(7,'"pipy.run"',1,'"5"','conversation',3,2,NULL,CAST('{"id":7,"kind":"pipy.run","scope":{"kind":"conversation","conversationId":3},"key":"5","history":"latest","fork":"initial","createdAt":2}' AS BLOB));
INSERT INTO "documents" VALUES(8,'"pi.generation.next"',0,'','task',5,4,NULL,CAST('{"id":8,"kind":"pi.generation.next","scope":{"kind":"task","taskId":5},"createdAt":4}' AS BLOB));
INSERT INTO "documents" VALUES(9,'"pi.tool.round-order"',0,'','conversation',3,4,NULL,CAST('{"id":9,"kind":"pi.tool.round-order","scope":{"kind":"conversation","conversationId":3},"history":"latest","fork":"initial","createdAt":4}' AS BLOB));
INSERT INTO "documents" VALUES(10,'"pi.provider"',0,'','conversation',3,4,NULL,CAST('{"id":10,"kind":"pi.provider","scope":{"kind":"conversation","conversationId":3},"history":"latest","fork":"initial","createdAt":4}' AS BLOB));
INSERT INTO "documents" VALUES(11,'"pi.generation.partial"',0,'','task',5,7,NULL,CAST('{"id":11,"kind":"pi.generation.partial","scope":{"kind":"task","taskId":5},"createdAt":7}' AS BLOB));
INSERT INTO "documents" VALUES(12,'"pi.generation.receipt"',0,'','task',5,8,NULL,CAST('{"id":12,"kind":"pi.generation.receipt","scope":{"kind":"task","taskId":5},"createdAt":8}' AS BLOB));
INSERT INTO "documents" VALUES(13,'"pi.usage"',0,'','conversation',3,9,NULL,CAST('{"id":13,"kind":"pi.usage","scope":{"kind":"conversation","conversationId":3},"history":"latest","fork":"initial","createdAt":9}' AS BLOB));
INSERT INTO "documents" VALUES(16,'"pi.generation.round"',0,'','task',5,9,NULL,CAST('{"id":16,"kind":"pi.generation.round","scope":{"kind":"task","taskId":5},"createdAt":9}' AS BLOB));
INSERT INTO "documents" VALUES(17,'"pi.tool.progress"',0,'','task',15,12,NULL,CAST('{"id":17,"kind":"pi.tool.progress","scope":{"kind":"task","taskId":15},"createdAt":12}' AS BLOB));
INSERT INTO "documents" VALUES(19,'"pi.inbox"',0,'','conversation',3,13,NULL,CAST('{"id":19,"kind":"pi.inbox","scope":{"kind":"conversation","conversationId":3},"history":"latest","fork":"initial","createdAt":13}' AS BLOB));
CREATE TABLE durable_metadata (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            next_id INTEGER NOT NULL,
            next_seq INTEGER NOT NULL
        ) STRICT;
INSERT INTO "durable_metadata" VALUES(1,20,14);
CREATE TABLE durable_schema (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        version INTEGER NOT NULL CHECK (version >= 0)
    ) STRICT;
INSERT INTO "durable_schema" VALUES(1,2);
CREATE TABLE entries (
            id INTEGER PRIMARY KEY,
            conversation_id INTEGER NOT NULL,
            head INTEGER,
            commit_seq INTEGER NOT NULL,
            record BLOB NOT NULL
        ) STRICT;
INSERT INTO "entries" VALUES(4,3,NULL,2,CAST('{"kind":"pi.user","model":[{"codec_version":1,"nodes":[{"tag":"AgentUserMessage","children":[1],"keys":["content"]},{"tag":"ProductContent","children":[2],"keys":["value"]},{"tag":"string","value":"696e707574"}]}],"id":4,"conversationId":3}' AS BLOB));
INSERT INTO "entries" VALUES(14,3,NULL,9,CAST('{"kind":"pi.assistant","model":[{"codec_version":1,"nodes":[{"tag":"AgentAssistantMessage","children":[1,3,10,11,12,26,27,28,29,30],"keys":["content","tool_calls","stop_reason","error_message","usage","provider","model","provider_thinking_level","blocks","api"]},{"tag":"ProductContent","children":[2],"keys":["value"]},{"tag":"string","value":"646f6e65"},{"tag":"tuple","children":[4]},{"tag":"AgentToolCall","children":[5,6,7,9],"keys":["provider_correlation_id","tool_name","arguments_json","thought_signature"]},{"tag":"string","value":"63616c6c3a30"},{"tag":"string","value":"6b65796564"},{"tag":"ProductContent","children":[8],"keys":["value"]},{"tag":"string","value":"207b202278223a202031207d20"},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"AgentMessageUsage","children":[13,14,15,16,17,18,24,25],"keys":["input","output","cache_read","cache_write","total_tokens","cost","reasoning","cache_write_1h"]},{"tag":"scalar","value":16},{"tag":"scalar","value":10},{"tag":"scalar","value":4},{"tag":"scalar","value":0},{"tag":"scalar","value":30},{"tag":"AgentUsageCost","children":[19,20,21,22,23],"keys":["input","output","cache_read","cache_write","total"]},{"tag":"scalar","value":0.0},{"tag":"scalar","value":0.0},{"tag":"scalar","value":0.0},{"tag":"scalar","value":0.0},{"tag":"scalar","value":0.0},{"tag":"scalar","value":3},{"tag":"scalar","value":null},{"tag":"string","value":"6f70656e6169"},{"tag":"string","value":"6770742d74657374"},{"tag":"scalar","value":null},{"tag":"tuple","children":[]},{"tag":"string","value":"6f70656e61692d636f6d706c6574696f6e73"}]}],"data":{"receipt":{"envelope_version":1,"definition":"pi.generation","definition_version":2,"phase":"settle","role":"provider_outcome","identity":{"attempt":"7db2517aad0e4da5bec32446da515a28","request":"7e359862445a4157a4930a5f4ada6c49","cutoff":4},"payload":{"codec_version":1,"nodes":[{"tag":"ProviderTurnOutcome","children":[1,37,38,39],"keys":["result","cancellation_reason","partial","retry_wait_cancelled"]},{"tag":"ProviderResult","children":[2,3,4,5,6,7,8,14,18,19,20,26,27,36],"keys":["status","provider_name","model_id","started_at","ended_at","final_text","usage","metadata","error_type","error_message","tool_calls","provider_thinking_level","content_blocks","api"]},{"tag":"HarnessStatus","value":"succeeded"},{"tag":"string","value":"6f70656e6169"},{"tag":"string","value":"6770742d74657374"},{"tag":"datetime","value":"2026-12-29T00:47:25.036845+00:00","fold":0,"timezone_name":"555443"},{"tag":"datetime","value":"2026-12-29T00:47:25.038315+00:00","fold":0,"timezone_name":"555443"},{"tag":"string","value":"646f6e65"},{"tag":"mapping","children":[9,10,11,12,13],"keys":["696e7075745f746f6b656e73","6f75747075745f746f6b656e73","746f74616c5f746f6b656e73","6361636865645f746f6b656e73","726561736f6e696e675f746f6b656e73"]},{"tag":"scalar","value":20},{"tag":"scalar","value":10},{"tag":"scalar","value":30},{"tag":"scalar","value":4},{"tag":"scalar","value":3},{"tag":"mapping","children":[15,16,17],"keys":["70726f76696465725f726573706f6e73655f73746f72655f726571756573746564","726573706f6e73655f6f626a656374","66696e6973685f726561736f6e"]},{"tag":"scalar","value":false},{"tag":"string","value":"756e6b6e6f776e"},{"tag":"string","value":"746f6f6c5f63616c6c73"},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"tuple","children":[21]},{"tag":"ProviderToolCall","children":[22,23,24,25],"keys":["provider_correlation_id","tool_name","arguments_json","thought_signature"]},{"tag":"string","value":"63616c6c3a30"},{"tag":"string","value":"6b65796564"},{"tag":"string","value":"207b202278223a202031207d20"},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"tuple","children":[28,31]},{"tag":"TextContent","children":[29,30],"keys":["text","signature"]},{"tag":"string","value":"646f6e65"},{"tag":"scalar","value":null},{"tag":"ProviderToolCall","children":[32,33,34,35],"keys":["provider_correlation_id","tool_name","arguments_json","thought_signature"]},{"tag":"string","value":"63616c6c3a30"},{"tag":"string","value":"6b65796564"},{"tag":"string","value":"207b202278223a202031207d20"},{"tag":"scalar","value":null},{"tag":"string","value":"6f70656e61692d636f6d706c6574696f6e73"},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"scalar","value":false}]},"settings":{"version":1,"provider":"openai","model":"gpt-test","api":"openai-completions","thinking":null,"semantics":{"reasoning_effort":null,"reasoning_off":false,"reasoning_summary":null,"include_encrypted_reasoning":false,"thinking_disabled":false,"force_adaptive_thinking":false,"supports_tool_search":false,"transcript":{"supports_mid_convo_system_messages":false,"supports_additional_tools":false,"supports_mid_convo_tool_additions":false,"supports_mid_convo_tool_changes":false,"supports_mid_convo_effort":false,"instruction_role":"system","requires_thinking_as_text":false,"requires_reasoning_content":false},"responses_cache":null,"anthropic_cache":null},"transport_profile":"json-client-v1","options":{"retry":null,"timeout_seconds":300.0,"transport":"auto","connect_timeout_seconds":15.0},"pricing":null,"runtime_override":true,"material":{"version":1,"store_id":"d691bfb6b3e5408eadc3c1cfabc0d4ca","material_id":"fe8f2188cb214ab98fc6aba9044455c9"}}},"request":{"codec_version":1,"nodes":[{"tag":"AgentProviderRequestSnapshot","children":[1,31],"keys":["request","advertised_tool_names"]},{"tag":"ProviderRequest","children":[2,3,4,5,6,7,8,9,10,14,24,25,26,27,28,29,30],"keys":["system_prompt","user_prompt","provider_name","model_id","cwd","provider_turn_index","provider_turn_label","tool_observation","messages","available_tools","attachments","provider_header_callback","session_id","cache_retention","system_messages","hidden_tool_names","undeclared_tool_names"]},{"tag":"string","value":""},{"tag":"string","value":"696e707574"},{"tag":"string","value":"6f70656e6169"},{"tag":"string","value":"6770742d74657374"},{"tag":"path","value":"40524f4f5440"},{"tag":"scalar","value":0},{"tag":"string","value":"696e697469616c"},{"tag":"scalar","value":null},{"tag":"tuple","children":[11]},{"tag":"AgentUserMessage","children":[12],"keys":["content"]},{"tag":"ProductContent","children":[13],"keys":["value"]},{"tag":"string","value":"696e707574"},{"tag":"tuple","children":[15]},{"tag":"ToolDefinition","children":[16,17,18,23],"keys":["name","description","input_schema","schema_mode"]},{"tag":"string","value":"6b65796564"},{"tag":"string","value":"6b65796564"},{"tag":"mapping","children":[19,20],"keys":["74797065","70726f70657274696573"]},{"tag":"string","value":"6f626a656374"},{"tag":"mapping","children":[21],"keys":["78"]},{"tag":"mapping","children":[22],"keys":["74797065"]},{"tag":"string","value":"696e7465676572"},{"tag":"string","value":"737472696374"},{"tag":"tuple","children":[]},{"tag":"scalar","value":null},{"tag":"string","value":"3862306538323339343765623432653661653461383833383865383430356166"},{"tag":"scalar","value":null},{"tag":"tuple","children":[]},{"tag":"tuple","children":[]},{"tag":"tuple","children":[]},{"tag":"tuple","children":[32]},{"tag":"string","value":"6b65796564"}]}},"id":14,"conversationId":3,"byTaskId":5}' AS BLOB));
CREATE TABLE record_ids (
            id INTEGER PRIMARY KEY,
            record_type TEXT NOT NULL CHECK (record_type IN
                ('conversation', 'entry', 'task', 'submission', 'document'))
        ) STRICT;
INSERT INTO "record_ids" VALUES(2,'document');
INSERT INTO "record_ids" VALUES(3,'conversation');
INSERT INTO "record_ids" VALUES(4,'entry');
INSERT INTO "record_ids" VALUES(5,'task');
INSERT INTO "record_ids" VALUES(6,'submission');
INSERT INTO "record_ids" VALUES(7,'document');
INSERT INTO "record_ids" VALUES(8,'document');
INSERT INTO "record_ids" VALUES(9,'document');
INSERT INTO "record_ids" VALUES(10,'document');
INSERT INTO "record_ids" VALUES(11,'document');
INSERT INTO "record_ids" VALUES(12,'document');
INSERT INTO "record_ids" VALUES(13,'document');
INSERT INTO "record_ids" VALUES(14,'entry');
INSERT INTO "record_ids" VALUES(15,'task');
INSERT INTO "record_ids" VALUES(16,'document');
INSERT INTO "record_ids" VALUES(17,'document');
INSERT INTO "record_ids" VALUES(18,'submission');
INSERT INTO "record_ids" VALUES(19,'document');
CREATE TABLE submission_requests (
            conversation_id INTEGER NOT NULL,
            request_id TEXT NOT NULL,
            submission_id INTEGER NOT NULL,
            PRIMARY KEY (conversation_id, request_id)
        ) STRICT;
CREATE TABLE submissions (
            id INTEGER PRIMARY KEY,
            conversation_id INTEGER NOT NULL,
            request_id TEXT,
            status TEXT NOT NULL CHECK (status IN
                ('queued', 'placed', 'done', 'unanswered')),
            record BLOB NOT NULL
        ) STRICT;
INSERT INTO "submissions" VALUES(6,3,NULL,'placed',CAST('{"conversationId":3,"type":"input","status":"placed","entry":4,"runId":5,"id":6}' AS BLOB));
INSERT INTO "submissions" VALUES(18,3,NULL,'queued',CAST('{"conversationId":3,"type":"input","status":"queued","id":18}' AS BLOB));
CREATE TABLE tasks (
            id INTEGER PRIMARY KEY,
            conversation_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'waiting',
                'sleeping', 'completing', 'terminal')),
            abort_requested INTEGER NOT NULL CHECK (abort_requested IN (0, 1)),
            background INTEGER NOT NULL CHECK (background IN (0, 1)),
            record BLOB NOT NULL
        ) STRICT;
INSERT INTO "tasks" VALUES(5,3,'"pi.generation"','waiting',0,0,CAST('{"id":5,"conversationId":3,"kind":"pi.generation","version":2,"input":{"codec_version":1,"nodes":[{"tag":"AgentProviderRequestSnapshot","children":[1,31],"keys":["request","advertised_tool_names"]},{"tag":"ProviderRequest","children":[2,3,4,5,6,7,8,9,10,14,24,25,26,27,28,29,30],"keys":["system_prompt","user_prompt","provider_name","model_id","cwd","provider_turn_index","provider_turn_label","tool_observation","messages","available_tools","attachments","provider_header_callback","session_id","cache_retention","system_messages","hidden_tool_names","undeclared_tool_names"]},{"tag":"string","value":""},{"tag":"string","value":"696e707574"},{"tag":"string","value":"6f70656e6169"},{"tag":"string","value":"6770742d74657374"},{"tag":"path","value":"40524f4f5440"},{"tag":"scalar","value":0},{"tag":"string","value":"696e697469616c"},{"tag":"scalar","value":null},{"tag":"tuple","children":[11]},{"tag":"AgentUserMessage","children":[12],"keys":["content"]},{"tag":"ProductContent","children":[13],"keys":["value"]},{"tag":"string","value":"696e707574"},{"tag":"tuple","children":[15]},{"tag":"ToolDefinition","children":[16,17,18,23],"keys":["name","description","input_schema","schema_mode"]},{"tag":"string","value":"6b65796564"},{"tag":"string","value":"6b65796564"},{"tag":"mapping","children":[19,20],"keys":["74797065","70726f70657274696573"]},{"tag":"string","value":"6f626a656374"},{"tag":"mapping","children":[21],"keys":["78"]},{"tag":"mapping","children":[22],"keys":["74797065"]},{"tag":"string","value":"696e7465676572"},{"tag":"string","value":"737472696374"},{"tag":"tuple","children":[]},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"tuple","children":[]},{"tag":"tuple","children":[]},{"tag":"tuple","children":[]},{"tag":"tuple","children":[32]},{"tag":"string","value":"6b65796564"}]},"background":false,"abortRequested":false,"state":{"status":"waiting","checkpoint":{"envelope_version":1,"definition":"pi.generation","definition_version":2,"phase":"tools","role":"provider_outcome","identity":{"attempt":"7db2517aad0e4da5bec32446da515a28","request":"7e359862445a4157a4930a5f4ada6c49","cutoff":4},"payload":{"codec_version":1,"nodes":[{"tag":"ProviderTurnOutcome","children":[1,37,38,39],"keys":["result","cancellation_reason","partial","retry_wait_cancelled"]},{"tag":"ProviderResult","children":[2,3,4,5,6,7,8,14,18,19,20,26,27,36],"keys":["status","provider_name","model_id","started_at","ended_at","final_text","usage","metadata","error_type","error_message","tool_calls","provider_thinking_level","content_blocks","api"]},{"tag":"HarnessStatus","value":"succeeded"},{"tag":"string","value":"6f70656e6169"},{"tag":"string","value":"6770742d74657374"},{"tag":"datetime","value":"2026-12-29T00:47:25.036845+00:00","fold":0,"timezone_name":"555443"},{"tag":"datetime","value":"2026-12-29T00:47:25.038315+00:00","fold":0,"timezone_name":"555443"},{"tag":"string","value":"646f6e65"},{"tag":"mapping","children":[9,10,11,12,13],"keys":["696e7075745f746f6b656e73","6f75747075745f746f6b656e73","746f74616c5f746f6b656e73","6361636865645f746f6b656e73","726561736f6e696e675f746f6b656e73"]},{"tag":"scalar","value":20},{"tag":"scalar","value":10},{"tag":"scalar","value":30},{"tag":"scalar","value":4},{"tag":"scalar","value":3},{"tag":"mapping","children":[15,16,17],"keys":["70726f76696465725f726573706f6e73655f73746f72655f726571756573746564","726573706f6e73655f6f626a656374","66696e6973685f726561736f6e"]},{"tag":"scalar","value":false},{"tag":"string","value":"756e6b6e6f776e"},{"tag":"string","value":"746f6f6c5f63616c6c73"},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"tuple","children":[21]},{"tag":"ProviderToolCall","children":[22,23,24,25],"keys":["provider_correlation_id","tool_name","arguments_json","thought_signature"]},{"tag":"string","value":"63616c6c3a30"},{"tag":"string","value":"6b65796564"},{"tag":"string","value":"207b202278223a202031207d20"},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"tuple","children":[28,31]},{"tag":"TextContent","children":[29,30],"keys":["text","signature"]},{"tag":"string","value":"646f6e65"},{"tag":"scalar","value":null},{"tag":"ProviderToolCall","children":[32,33,34,35],"keys":["provider_correlation_id","tool_name","arguments_json","thought_signature"]},{"tag":"string","value":"63616c6c3a30"},{"tag":"string","value":"6b65796564"},{"tag":"string","value":"207b202278223a202031207d20"},{"tag":"scalar","value":null},{"tag":"string","value":"6f70656e61692d636f6d706c6574696f6e73"},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"scalar","value":false}]},"settings":{"version":1,"provider":"openai","model":"gpt-test","api":"openai-completions","thinking":null,"semantics":{"reasoning_effort":null,"reasoning_off":false,"reasoning_summary":null,"include_encrypted_reasoning":false,"thinking_disabled":false,"force_adaptive_thinking":false,"supports_tool_search":false,"transcript":{"supports_mid_convo_system_messages":false,"supports_additional_tools":false,"supports_mid_convo_tool_additions":false,"supports_mid_convo_tool_changes":false,"supports_mid_convo_effort":false,"instruction_role":"system","requires_thinking_as_text":false,"requires_reasoning_content":false},"responses_cache":null,"anthropic_cache":null},"transport_profile":"json-client-v1","options":{"retry":null,"timeout_seconds":300.0,"transport":"auto","connect_timeout_seconds":15.0},"pricing":null,"runtime_override":true,"material":{"version":1,"store_id":"d691bfb6b3e5408eadc3c1cfabc0d4ca","material_id":"fe8f2188cb214ab98fc6aba9044455c9"}}},"on":[15],"policy":"allSettled"},"startedAt":1798505244960.844,"memos":{"pi.generation.material.7e359862445a4157a4930a5f4ada6c49":"fe8f2188cb214ab98fc6aba9044455c9"}}' AS BLOB));
INSERT INTO "tasks" VALUES(15,3,'"pi.tool"','running',0,0,CAST('{"id":15,"conversationId":3,"kind":"pi.tool","version":3,"input":{"kind":"model","assistant":14,"callId":"call:0"},"owner":5,"background":false,"abortRequested":false,"state":{"status":"running","checkpoint":{"phase":"execute","version":1,"intent":{"call":{"kind":"model","assistant":14,"callId":"call:0"},"key":"pipy-tool-753b5e764c454648b6a297f114188546","definition":{"implementation":"test.job","revision":"1","schema":{"type":"object","properties":{"x":{"type":"integer"}}},"schema_mode":"strict","output_schema":null,"execution_mode":null,"replay":"safe"},"arguments":{"x":1},"workspace":"@ROOT@"}}},"startedAt":1798505245102.689,"memos":{"pi.tool.call-key":"pipy-tool-753b5e764c454648b6a297f114188546"}}' AS BLOB));
CREATE INDEX conversations_by_owner_conversation
            ON conversations (owner_conversation_id, id);
CREATE INDEX conversations_by_owner_task
            ON conversations (owner_task_id, id);
CREATE INDEX entries_by_conversation
            ON entries (conversation_id, id DESC);
CREATE INDEX entry_heads_by_conversation
            ON entries (conversation_id, id DESC) WHERE head IS NOT NULL;
CREATE INDEX tasks_by_status ON tasks (status, id);
CREATE INDEX tasks_by_conversation
            ON tasks (conversation_id, id);
CREATE INDEX tasks_by_kind ON tasks (kind, id);
CREATE INDEX tasks_by_abort_requested
            ON tasks (abort_requested, id);
CREATE INDEX tasks_by_background
            ON tasks (background, id);
CREATE INDEX submissions_by_request
            ON submissions (conversation_id, request_id);
CREATE INDEX submissions_by_conversation
            ON submissions (conversation_id, id);
CREATE INDEX submissions_by_status
            ON submissions (status, id);
CREATE INDEX documents_by_address ON documents
            (kind, scope_kind, owner_id, family, key_value, created_at DESC,
            retired_at);
CREATE INDEX documents_by_scope
            ON documents (scope_kind, owner_id, id);
CREATE INDEX documents_by_scope_kind
            ON documents (scope_kind, owner_id, kind, id);
CREATE INDEX document_revisions_by_kind
            ON document_revisions (document_id, kind, seq DESC);
COMMIT;
PRAGMA application_id = 1346981977;
PRAGMA user_version = 2;
