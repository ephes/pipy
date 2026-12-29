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
CREATE TABLE durable_metadata (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            next_id INTEGER NOT NULL,
            next_seq INTEGER NOT NULL
        ) STRICT;
INSERT INTO "durable_metadata" VALUES(1,8,3);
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
INSERT INTO "tasks" VALUES(5,3,'"pi.generation"','pending',0,0,CAST('{"id":5,"conversationId":3,"kind":"pi.generation","version":2,"input":{"codec_version":1,"nodes":[{"tag":"AgentProviderRequestSnapshot","children":[1,31],"keys":["request","advertised_tool_names"]},{"tag":"ProviderRequest","children":[2,3,4,5,6,7,8,9,10,14,24,25,26,27,28,29,30],"keys":["system_prompt","user_prompt","provider_name","model_id","cwd","provider_turn_index","provider_turn_label","tool_observation","messages","available_tools","attachments","provider_header_callback","session_id","cache_retention","system_messages","hidden_tool_names","undeclared_tool_names"]},{"tag":"string","value":""},{"tag":"string","value":"696e707574"},{"tag":"string","value":"6f70656e6169"},{"tag":"string","value":"6770742d74657374"},{"tag":"path","value":"40524f4f5440"},{"tag":"scalar","value":0},{"tag":"string","value":"696e697469616c"},{"tag":"scalar","value":null},{"tag":"tuple","children":[11]},{"tag":"AgentUserMessage","children":[12],"keys":["content"]},{"tag":"ProductContent","children":[13],"keys":["value"]},{"tag":"string","value":"696e707574"},{"tag":"tuple","children":[15]},{"tag":"ToolDefinition","children":[16,17,18,23],"keys":["name","description","input_schema","schema_mode"]},{"tag":"string","value":"6b65796564"},{"tag":"string","value":"6b65796564"},{"tag":"mapping","children":[19,20],"keys":["74797065","70726f70657274696573"]},{"tag":"string","value":"6f626a656374"},{"tag":"mapping","children":[21],"keys":["78"]},{"tag":"mapping","children":[22],"keys":["74797065"]},{"tag":"string","value":"696e7465676572"},{"tag":"string","value":"737472696374"},{"tag":"tuple","children":[]},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"scalar","value":null},{"tag":"tuple","children":[]},{"tag":"tuple","children":[]},{"tag":"tuple","children":[]},{"tag":"tuple","children":[32]},{"tag":"string","value":"6b65796564"}]},"background":false,"abortRequested":false,"state":{"status":"pending","checkpoint":{"envelope_version":1,"definition":"pi.generation","definition_version":2,"phase":"prepare","role":"prepare","identity":{"attempt":"198b442107a040a79883c15650965ae3","request":"6ed10630eb0f4f1dbe019e643bc02ada","cutoff":0},"payload":{"codec_version":1,"nodes":[{"tag":"scalar","value":null}]},"settings":null}}}' AS BLOB));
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
