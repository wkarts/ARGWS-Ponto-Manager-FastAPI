CREATE FUNCTION pm_revoke_sessions() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
    UPDATE web_session SET revoked_at=floor(extract(epoch FROM clock_timestamp()))::bigint
    WHERE username=NEW.username AND revoked_at IS NULL;
    RETURN NEW;
END;
$$;
CREATE TRIGGER web_session_password_revocation AFTER UPDATE OF password_hash ON account
FOR EACH ROW WHEN (OLD.password_hash IS DISTINCT FROM NEW.password_hash) EXECUTE FUNCTION pm_revoke_sessions();

CREATE FUNCTION pm_build_headquarters() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
    IF current_setting('ponto.legacy_import', true) IS DISTINCT FROM 'yes' THEN
        INSERT INTO establishment(company_id,name,is_headquarters) VALUES(NEW.id,'Matriz',1);
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER company_create_headquarters AFTER INSERT ON company
FOR EACH ROW EXECUTE FUNCTION pm_build_headquarters();

CREATE FUNCTION pm_guard_establishment() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        IF OLD.is_headquarters=1 THEN
            RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='Matriz não pode ser removida';
        END IF;
        RETURN OLD;
    END IF;
    IF (NEW.id,NEW.company_id,NEW.is_headquarters) IS DISTINCT FROM (OLD.id,OLD.company_id,OLD.is_headquarters) THEN
        RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='Escopo do estabelecimento não pode mudar';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER establishment_scope_immutable BEFORE UPDATE OF id,company_id,is_headquarters ON establishment
FOR EACH ROW EXECUTE FUNCTION pm_guard_establishment();
CREATE TRIGGER establishment_headquarters_not_removed BEFORE DELETE ON establishment
FOR EACH ROW EXECUTE FUNCTION pm_guard_establishment();

CREATE FUNCTION pm_guard_device() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
    IF TG_OP='INSERT' AND NEW.establishment_id IS NULL THEN
        SELECT id INTO NEW.establishment_id FROM establishment WHERE company_id=NEW.company_id AND is_headquarters=1;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM establishment WHERE id=NEW.establishment_id AND company_id=NEW.company_id) THEN
        RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='Equipamento fora do estabelecimento';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER device_verify_establishment BEFORE INSERT OR UPDATE OF establishment_id,company_id ON device
FOR EACH ROW EXECUTE FUNCTION pm_guard_device();

CREATE FUNCTION pm_register_delivery_order() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
    IF current_setting('ponto.legacy_import', true) IS DISTINCT FROM 'yes' THEN
        INSERT INTO connector_command_delivery_ordinal(establishment_id,delivery_id) VALUES(NEW.establishment_id,NEW.delivery_id);
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER connector_command_number_delivery AFTER INSERT ON connector_push_delivery
FOR EACH ROW EXECUTE FUNCTION pm_register_delivery_order();

CREATE FUNCTION pm_immutable_archive() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
    RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='Arquivo histórico imutável';
END;
$$;
CREATE TRIGGER generated_report_keep BEFORE UPDATE OR DELETE ON generated_report
FOR EACH ROW EXECUTE FUNCTION pm_immutable_archive();
CREATE TRIGGER legacy_closing_archive_keep BEFORE UPDATE OR DELETE ON legacy_closing_archive
FOR EACH ROW EXECUTE FUNCTION pm_immutable_archive();
CREATE TRIGGER legacy_closing_audit_keep BEFORE UPDATE OR DELETE ON legacy_closing_audit
FOR EACH ROW EXECUTE FUNCTION pm_immutable_archive();
