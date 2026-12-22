import { randomBase62 } from './ids.ts';

export type ErrorType =
  | 'invalid_request_error'
  | 'authentication_error'
  | 'permission_error'
  | 'not_found_error'
  | 'conflict_error'
  | 'memory_path_conflict_error'
  | 'memory_precondition_failed_error'
  | 'request_too_large'
  | 'api_error';

const STATUS: Record<ErrorType, number> = {
  invalid_request_error: 400,
  authentication_error: 401,
  permission_error: 403,
  not_found_error: 404,
  conflict_error: 409,
  memory_path_conflict_error: 409,
  memory_precondition_failed_error: 409,
  request_too_large: 413,
  api_error: 500,
};

/** Thrown from handlers; serialized in Anthropic's error envelope. */
export class ApiError extends Error {
  readonly type: ErrorType;
  readonly status: number;
  readonly extra: Record<string, unknown>;
  constructor(type: ErrorType, message: string, extra: Record<string, unknown> = {}) {
    super(message);
    this.type = type;
    this.status = STATUS[type];
    this.extra = extra;
  }
}

export const badRequest = (m: string) => new ApiError('invalid_request_error', m);
export const notFound = (what: string) => new ApiError('not_found_error', `${what} not found`);

export const newRequestId = () => `req_01${randomBase62(22)}`;

export function errorBody(err: ApiError, requestId: string) {
  return {
    type: 'error',
    error: { type: err.type, message: err.message, ...err.extra },
    request_id: requestId,
  };
}
