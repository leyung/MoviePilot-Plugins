// MoviePilot’s plugin client can return either the host envelope or a raw plugin payload.
export function unwrapResponse(response) {
  if (typeof response?.success === 'boolean' && typeof response.message === 'string' && 'data' in response) {
    if (!response.success) throw new Error(response.message)
    return response.data
  }
  return response
}
